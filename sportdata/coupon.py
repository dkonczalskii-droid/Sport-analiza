"""Kupon dnia: codziennie kilka typów o najwyższym prawdopodobieństwie, z kursami do zagrania, i uczciwe rozliczenie.

Zasady (stałe niżej, sprawdzone w backteście `backtest` na kursach sprzed meczu):
- kandydaci: mecze od teraz do końca następnego dnia (czas polski), z kursami przed meczem i prognozą,
  bez ostrzeżeń „kiedy nie ufać modelowi” (rozbieżność z kursami ≥ TRUST_GAP, mało meczów drużyny),
- rynki: 1X2 (prognoza łączona model + kursy) i Over/Under 2,5 (rynek łączony z modelem wagą z backtestu O/U),
- z każdego meczu jeden typ: najbardziej prawdopodobny, z kursem co najmniej MIN_ODDS
  (kurs 1,10 nic nie wnosi, a zwiększa liczbę meczów, które muszą wejść),
- na kupon trafia LEGS typów o najwyższym prawdopodobieństwie, każdy z p ≥ MIN_PROB; mniej niż 2 → brak kuponu,
- kurs = kurs sprzed meczu (średnia rynku; Pinnacle tylko, gdy plik go ma), czyli taki, jaki realnie da się dostać u jednego bukmachera.
Kupon zapisujemy raz dziennie i potem już go nie zmieniamy – wynik liczy się uczciwie, bez poprawiania po fakcie.

Ważne: prognoza prawie pokrywa się z kursami (model niewiele dodaje do rynku), więc oczekiwany wynik kuponu jest
zwykle lekko ujemny: marża bukmachera mnoży się przez liczbę meczów. Aplikacja pokazuje to wprost."""
from datetime import datetime, timedelta, timezone
from .config import iso
from . import stats as stats_mod
from .model import market_probs, market_probs2, blend, version, TRUST_GAP, FEW_MATCHES

try:
    from zoneinfo import ZoneInfo
    PL_TZ = ZoneInfo("Europe/Warsaw")
except Exception:   # brak bazy stref czasowych – zimowy czas polski
    PL_TZ = timezone(timedelta(hours=1))

LEGS = 3            # ile typów na kuponie
MIN_PROB = 0.55     # minimalne prawdopodobieństwo jednego typu
MIN_ODDS = 1.25     # minimalny kurs jednego typu
LEAD_MIN = 15       # mecz musi zaczynać się co najmniej 15 min po utworzeniu kuponu
VOID_DAYS = 3       # mecz bez wyniku 3 dni po terminie (przełożony, odwołany) → typ zwrócony (kurs 1)

SCHEMA = """
CREATE TABLE IF NOT EXISTS coupons (
    day TEXT PRIMARY KEY,            -- dzień kuponu (czas polski)
    created_at TEXT,
    status TEXT,                     -- pending / won / lost / void / none (brak kuponu tego dnia)
    odds REAL, prob REAL,            -- kurs łączny i łączne prawdopodobieństwo w chwili utworzenia
    settled_at TEXT
);
CREATE TABLE IF NOT EXISTS coupon_legs (
    day TEXT, match_id INTEGER,
    market TEXT,                     -- 1X2 / OU
    pick INTEGER,                    -- 1X2: 0 = 1, 1 = X, 2 = 2; OU: 0 = Over 2,5, 1 = Under 2,5
    odds REAL, prob REAL,
    result TEXT,                     -- pending / won / lost / void
    model_version TEXT,              -- wersja modelu, która wybrała typ
    PRIMARY KEY (day, match_id)
);
"""

LABELS = {"1X2": ("1", "X", "2"), "OU": ("Over 2,5", "Under 2,5")}


def ensure(con):
    from .db import migrate
    con.executescript(SCHEMA)
    migrate(con, (("coupon_legs", ("model_version",)),))


def pl_day(dt):
    return dt.astimezone(PL_TZ).date().isoformat()


def leg_won(market, pick, hg, ag):
    if market == "1X2":
        return pick == (0 if hg > ag else 1 if hg == ag else 2)
    return pick == (0 if hg + ag > 2 else 1)


def best_pick(p1x2, odds1x2, p_ou=None, odds_ou=None):
    """Najbardziej prawdopodobny typ w meczu z kursem ≥ MIN_ODDS: (rynek, typ, p, kurs) albo None."""
    cands = []
    if p1x2 and odds1x2:
        cands += [("1X2", i, p1x2[i], odds1x2[i]) for i in range(3)]
    if p_ou and odds_ou:
        cands += [("OU", i, p_ou[i], odds_ou[i]) for i in range(2)]
    cands = [c for c in cands if c[3] and c[3] >= MIN_ODDS and c[2] >= MIN_PROB]
    return max(cands, key=lambda c: c[2]) if cands else None


def choose(picks):
    """picks: [(match_id, (rynek, typ, p, kurs))] -> LEGS typów o najwyższym p (co najmniej 2) albo []."""
    picks = sorted(picks, key=lambda x: -x[1][2])[:LEGS]
    return picks if len(picks) >= 2 else []


def candidates(con, model, now, book, ou_w):
    """Typy z meczów od teraz do końca jutra (czas polski), bez meczów z ostrzeżeniem."""
    end = datetime.fromisoformat(pl_day(now)).replace(tzinfo=PL_TZ) + timedelta(days=2)
    used = {r[0] for r in con.execute("""SELECT l.match_id FROM coupon_legs l JOIN coupons c ON c.day=l.day
                                         WHERE c.status='pending'""")}
    out = []
    for r in con.execute("""SELECT m.id, m.home_id, m.away_id, p.* FROM matches m JOIN predictions p ON p.match_id=m.id
                            WHERE m.status IN ('SCHEDULED','TIMED') AND m.utc_date > ? AND m.utc_date < ?""",
                         (iso(now + timedelta(minutes=LEAD_MIN)), iso(end.astimezone(timezone.utc)))):
        o = book.get(r["id"]) or {}
        mk = market_probs(o.get("pre"))
        if r["id"] in used or not mk:
            continue
        raw = [r["m_home"], r["m_draw"], r["m_away"]] if r["m_home"] is not None else [r["p_home"], r["p_draw"], r["p_away"]]
        if max(abs(a - b) for a, b in zip(raw, mk)) >= TRUST_GAP:
            continue
        if min(model.n_matches.get(r["home_id"], 0), model.n_matches.get(r["away_id"], 0)) < FEW_MATCHES:
            continue
        p_ou = None
        if o.get("ou_pre") and r["p_over25"] is not None:
            p_ou = blend([r["p_over25"], 1 - r["p_over25"]], market_probs2(o["ou_pre"]), ou_w)
        pick = best_pick([r["p_home"], r["p_draw"], r["p_away"]], o["pre"], p_ou, o.get("ou_pre"))
        if pick:
            out.append((r["id"], pick))
    return out


def make_today(con, model, now, book, ou_w=0.0):
    """Tworzy kupon na dziś, jeśli jeszcze go nie ma (albo był „brak” – wtedy próbuje ponownie)."""
    ensure(con)
    day = pl_day(now)
    row = con.execute("SELECT status FROM coupons WHERE day=?", (day,)).fetchone()
    if row and row["status"] != "none":
        return f"kupon na {day} już jest ({row['status']})"
    legs = choose(candidates(con, model, now, book, ou_w))
    stamp = now.isoformat(timespec="seconds")
    if not legs:
        con.execute("INSERT OR REPLACE INTO coupons (day, created_at, status) VALUES (?,?, 'none')", (day, stamp))
        con.commit()
        return f"{day}: brak kuponu (za mało pewnych typów z kursami)"
    odds = prob = 1.0
    for mid, (market, pick, p, o) in legs:
        odds *= o
        prob *= p
        con.execute("""INSERT OR REPLACE INTO coupon_legs (day, match_id, market, pick, odds, prob, result, model_version)
                       VALUES (?,?,?,?,?,?, 'pending', ?)""", (day, mid, market, pick, o, p, version()))
    con.execute("INSERT OR REPLACE INTO coupons (day, created_at, status, odds, prob) VALUES (?,?, 'pending', ?, ?)",
                (day, stamp, odds, prob))
    con.commit()
    return f"{day}: {len(legs)} typy, kurs {odds:.2f}, szansa {prob:.0%}"


def settle(con, now):
    """Rozlicza typy i kupony po wynikach z bazy. Zwraca liczbę rozliczonych kuponów."""
    ensure(con)
    for leg in con.execute("""SELECT l.day, l.match_id, l.market, l.pick, m.status, m.home_goals hg, m.away_goals ag,
                                     m.utc_date FROM coupon_legs l LEFT JOIN matches m ON m.id=l.match_id
                              WHERE l.result='pending'""").fetchall():
        res = None
        if leg["status"] in ("FINISHED", "AWARDED") and leg["hg"] is not None:
            res = "won" if leg_won(leg["market"], leg["pick"], leg["hg"], leg["ag"]) else "lost"
        elif leg["status"] in ("POSTPONED", "CANCELLED") or leg["utc_date"] is None or \
                leg["utc_date"] < iso(now - timedelta(days=VOID_DAYS)):
            res = "void"
        if res:
            con.execute("UPDATE coupon_legs SET result=? WHERE day=? AND match_id=?", (res, leg["day"], leg["match_id"]))
    done = 0
    for c in con.execute("SELECT day FROM coupons WHERE status='pending'").fetchall():
        legs = con.execute("SELECT result, odds FROM coupon_legs WHERE day=?", (c["day"],)).fetchall()
        rs = [l["result"] for l in legs]
        if "lost" in rs:
            status = "lost"
        elif "pending" in rs:
            continue
        else:
            status = "won" if "won" in rs else "void"
        con.execute("UPDATE coupons SET status=?, settled_at=? WHERE day=?",
                    (status, now.isoformat(timespec="seconds"), c["day"]))
        done += 1
    con.commit()
    return done


def payout(legs):
    """Kurs do wypłaty: iloczyn kursów typów, zwrócone typy liczą się jako 1."""
    out = 1.0
    for l in legs:
        out *= 1.0 if l["result"] == "void" else l["odds"]
    return out


def summary(con):
    """Dane dla zakładki Kupon: dzisiejszy kupon, historia, bilans (stawka 1 j.)."""
    ensure(con)
    legs = {}
    for l in con.execute("""SELECT l.*, m.competition comp, m.home_id home, m.away_id away, m.utc_date date,
                                   m.status, m.home_goals hg, m.away_goals ag
                            FROM coupon_legs l LEFT JOIN matches m ON m.id=l.match_id"""):
        legs.setdefault(l["day"], []).append(dict(l))
    coupons = []
    for c in con.execute("SELECT * FROM coupons ORDER BY day DESC LIMIT 60"):
        ls = sorted(legs.get(c["day"], []), key=lambda l: l["date"] or "")
        coupons.append({"day": c["day"], "status": c["status"], "odds": c["odds"], "prob": c["prob"],
                        "payout": payout(ls) if c["status"] == "won" else None,
                        "legs": [{"match": l["match_id"], "market": l["market"], "pick": l["pick"],
                                  "label": LABELS[l["market"]][l["pick"]], "odds": l["odds"], "prob": l["prob"],
                                  "result": l["result"], "comp": l["comp"], "home": l["home"], "away": l["away"],
                                  "date": l["date"], "status": l["status"], "hg": l["hg"], "ag": l["ag"]}
                                 for l in ls]})
    st = {"n": 0, "won": 0, "expected": 0.0, "staked": 0, "profit": 0.0, "legs": 0, "legs_won": 0, "legs_expected": 0.0}
    profits = []
    for c in con.execute("SELECT * FROM coupons WHERE status IN ('won','lost') ORDER BY day"):
        ls = legs.get(c["day"], [])
        st["n"] += 1
        st["won"] += c["status"] == "won"
        st["expected"] += c["prob"] or 0
        profits.append(payout(ls) - 1 if c["status"] == "won" else -1)
        st["profit"] += profits[-1]
    for ls in legs.values():
        for l in ls:
            if l["result"] in ("won", "lost"):
                st["legs"] += 1
                st["legs_won"] += l["result"] == "won"
                st["legs_expected"] += l["prob"]
    b = stats_mod.bets(profits)
    st.update(roi_lo=b["roi_lo"], roi_hi=b["roi_hi"], max_dd=b["max_dd"])
    return {"coupons": coupons, "stats": st,
            "rules": {"legs": LEGS, "min_prob": MIN_PROB, "min_odds": MIN_ODDS}}


def backtest(matches, end_date, weeks=26):
    """Te same zasady na rozegranych meczach z ostatnich `weeks` tygodni: kupon z meczów jednego dnia,
    prawdopodobieństwa z kursów przed meczem (bez marży) – prognoza łączona prawie się z nimi pokrywa.
    matches: dicty jak w run.finished_matches (date, hg, ag, odds_pre, ou_pre)."""
    start = iso(end_date - timedelta(weeks=weeks))
    by_day = {}
    for m in matches:
        if m["date"] < start or not m.get("odds_pre"):
            continue
        mk = market_probs(m["odds_pre"])
        ou = m.get("ou_pre")
        pick = best_pick(mk, m["odds_pre"], market_probs2(ou) if ou else None, ou)
        if pick:
            by_day.setdefault(pl_day(datetime.fromisoformat(m["date"].replace("Z", "+00:00"))), []).append((m, pick))
    st = {"weeks": weeks, "days": 0, "n": 0, "won": 0, "expected": 0.0, "profit": 0.0, "odds": 0.0}
    profits = []
    for day, picks in sorted(by_day.items()):
        st["days"] += 1
        legs = sorted(picks, key=lambda x: -x[1][2])[:LEGS]
        if len(legs) < 2:
            continue
        odds = prob = 1.0
        ok = True
        for m, (market, pick, p, o) in legs:
            odds *= o
            prob *= p
            ok = ok and leg_won(market, pick, m["hg"], m["ag"])
        st["n"] += 1
        st["won"] += ok
        st["expected"] += prob
        st["odds"] += odds
        st["profit"] += odds - 1 if ok else -1
        profits.append(odds - 1 if ok else -1)
    if st["n"]:
        st["avg_odds"] = st["odds"] / st["n"]
        st["roi"] = st["profit"] / st["n"]
        b = stats_mod.bets(profits)
        st.update(roi_lo=b["roi_lo"], roi_hi=b["roi_hi"], max_dd=b["max_dd"], lose_streak=b["lose_streak"])
    return st
