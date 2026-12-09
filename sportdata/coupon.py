"""Kupon dnia: codziennie kilka typów o najwyższym prawdopodobieństwie, z kursami do zagrania, i uczciwe rozliczenie.

Zasady (stałe niżej, sprawdzone w backteście `backtest` na kursach sprzed meczu):
- kandydaci: mecze od teraz do końca następnego dnia (czas polski), z kursami przed meczem i prognozą,
  bez ostrzeżeń „kiedy nie ufać modelowi” (rozbieżność z kursami ≥ TRUST_GAP, mało meczów drużyny),
- rynek: 1X2 (prognoza łączona model + kursy). Over/Under 2,5 wypadł w wersji 2026.12.5: PropLine pobieramy tylko
  dla 1X2, a stary średni kurs O/U z football-data.co.uk bywa sprzed kilku dni (rynek już się przesunął),
- z każdego meczu jeden typ: najbardziej prawdopodobny, z kursem co najmniej MIN_ODDS
  (kurs 1,10 nic nie wnosi, a zwiększa liczbę meczów, które muszą wejść),
- na kupon trafia LEGS typów o najwyższym prawdopodobieństwie, każdy z p ≥ MIN_PROB; gdy przechodzi tylko jeden mecz,
  kupon ma jeden typ (od 9.12.2026, wcześniej brak kuponu), ale dopiero od SINGLE_FROM_HOUR czasu polskiego – rano
  czekamy, czy świeże kursy nie dołożą kolejnych meczów (kupon raz zapisany się nie zmienia); 0 typów → brak kuponu,
- kurs = najlepszy ŚWIEŻY kurs polskiego bukmachera z PropLine (≤ value.FRESH_MAX_AGE_H godzin, z nazwą bukmachera),
  czyli taki, jaki naprawdę da się zagrać; mecz bez świeżego kursu PL (np. Ekstraklasa) nie trafia na kupon.
  Typy mogą pochodzić od różnych bukmacherów – przy każdym typie widać, u którego.
Kupon zapisujemy raz dziennie i potem już go nie zmieniamy – wynik liczy się uczciwie, bez poprawiania po fakcie.

Ważne: prognoza prawie pokrywa się z kursami (model niewiele dodaje do rynku), więc oczekiwany wynik kuponu jest
zwykle lekko ujemny: marża bukmachera mnoży się przez liczbę meczów. Aplikacja pokazuje to wprost."""
from datetime import datetime, timedelta, timezone
from .config import iso
from . import stats as stats_mod
from .model import market_probs, market_for, version, TRUST_GAP, FEW_MATCHES
from . import value as value_mod
from .sources import propline

try:
    from zoneinfo import ZoneInfo
    PL_TZ = ZoneInfo("Europe/Warsaw")
except Exception:   # brak bazy stref czasowych – zimowy czas polski
    PL_TZ = timezone(timedelta(hours=1))

LEGS = 3            # ile typów na kuponie
MIN_PROB = 0.55     # minimalne prawdopodobieństwo jednego typu
MIN_ODDS = 1.25     # minimalny kurs jednego typu
MIN_LEGS = 1        # od 9.12.2026 kupon może mieć jeden typ (backtest 2019–26: wynik na kupon bez zmian, kupon w 85% dni zamiast 68%)
SINGLE_FROM_HOUR = 15   # kupon z jednego typu dopiero od 15:00 czasu polskiego (przebiegi 16:05 i 18:05)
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
    book TEXT,                       -- od 2026.12.5: polski bukmacher z kursem typu (wcześniej średnia rynku)
    PRIMARY KEY (day, match_id)
);
"""

LABELS = {"1X2": ("1", "X", "2"), "OU": ("Over 2,5", "Under 2,5")}


def ensure(con):
    from .db import migrate
    con.executescript(SCHEMA)
    migrate(con, (("coupon_legs", ("model_version", "book")),))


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


def choose(picks, single=True):
    """picks: [(match_id, (rynek, typ, p, kurs), …)] -> LEGS typów o najwyższym p (co najmniej MIN_LEGS) albo [].
    single=False: jeden typ to jeszcze za mało (rano – później mogą dojść mecze ze świeżymi kursami)."""
    picks = sorted(picks, key=lambda x: -x[1][2])[:LEGS]
    return picks if len(picks) >= (MIN_LEGS if single else max(MIN_LEGS, 2)) else []


def candidates(con, model, now, book, ou_w=None):
    """Typy z meczów od teraz do końca dnia kuponu (dziś, czas polski), bez meczów z ostrzeżeniem, ze świeżym kursem PL:
    [(id meczu, (rynek, typ, p, kurs), bukmacher)]. `ou_w` zostaje dla zgodności (O/U poza kuponem od 2026.12.5)."""
    pls = propline.latest(con)
    end = datetime.fromisoformat(pl_day(now)).replace(tzinfo=PL_TZ) + timedelta(days=1)   # od 5.12.2026 tylko mecze dnia kuponu (jak w backteście)
    used = {r[0] for r in con.execute("""SELECT l.match_id FROM coupon_legs l JOIN coupons c ON c.day=l.day
                                         WHERE c.status='pending'""")}
    out = []
    for r in con.execute("""SELECT m.id, m.home_id, m.away_id, p.* FROM matches m JOIN predictions p ON p.match_id=m.id
                            WHERE m.status IN ('SCHEDULED','TIMED') AND m.utc_date > ? AND m.utc_date < ?""",
                         (iso(now + timedelta(minutes=LEAD_MIN)), iso(end.astimezone(timezone.utc)))):
        o = book.get(r["id"]) or {}
        ref, books = value_mod.reference(pls.get(r["id"]), now)
        mk, _ = market_for(o.get("pre"), pls.get(r["id"]), now)   # rynek do ostrzeżenia: świeży Pinnacle albo średnia
        if r["id"] in used or not mk or not ref:
            continue
        raw = [r["m_home"], r["m_draw"], r["m_away"]] if r["m_home"] is not None else [r["p_home"], r["p_draw"], r["p_away"]]
        if max(abs(a - b) for a, b in zip(raw, mk)) >= TRUST_GAP:
            continue
        if min(model.n_matches.get(r["home_id"], 0), model.n_matches.get(r["away_id"], 0)) < FEW_MATCHES:
            continue
        pick = best_pick([r["p_home"], r["p_draw"], r["p_away"]], ref)
        if pick:
            out.append((r["id"], pick, value_mod.book_name(books[pick[1]])))
    return out


def make_today(con, model, now, book, ou_w=0.0):
    """Tworzy kupon na dziś, jeśli jeszcze go nie ma (albo był „brak” – wtedy próbuje ponownie)."""
    ensure(con)
    day = pl_day(now)
    row = con.execute("SELECT status FROM coupons WHERE day=?", (day,)).fetchone()
    if row and row["status"] != "none":
        return f"kupon na {day} już jest ({row['status']})"
    cands = candidates(con, model, now, book, ou_w)
    legs = choose(cands, now.astimezone(PL_TZ).hour >= SINGLE_FROM_HOUR)
    stamp = now.isoformat(timespec="seconds")
    if not legs:
        con.execute("INSERT OR REPLACE INTO coupons (day, created_at, status) VALUES (?,?, 'none')", (day, stamp))
        con.commit()
        if len(cands) == 1:
            return f"{day}: na razie 1 pewny typ – kupon z jednego typu dopiero od {SINGLE_FROM_HOUR}:00"
        return f"{day}: brak kuponu (za mało pewnych typów ze świeżymi kursami PL)"
    odds = prob = 1.0
    for mid, (market, pick, p, o), *bk in legs:
        odds *= o
        prob *= p
        con.execute("""INSERT OR REPLACE INTO coupon_legs (day, match_id, market, pick, odds, prob, result, model_version,
                                                           book) VALUES (?,?,?,?,?,?, 'pending', ?, ?)""",
                    (day, mid, market, pick, o, p, version(), bk[0] if bk else None))
    con.execute("INSERT OR REPLACE INTO coupons (day, created_at, status, odds, prob) VALUES (?,?, 'pending', ?, ?)",
                (day, stamp, odds, prob))
    con.commit()
    return f"{day}: {len(legs)} {'typ' if len(legs) == 1 else 'typy'}, kurs {odds:.2f}, szansa {prob:.0%}"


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
                                  "result": l["result"], "book": l.get("book"), "comp": l["comp"], "home": l["home"], "away": l["away"],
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
            "rules": {"legs": LEGS, "min_legs": MIN_LEGS, "single_from": SINGLE_FROM_HOUR, "min_prob": MIN_PROB, "min_odds": MIN_ODDS}}


def backtest(matches, end_date, weeks=26):
    """Te same zasady na rozegranych meczach z ostatnich `weeks` tygodni: kupon z meczów jednego dnia,
    prawdopodobieństwa z kursów przed meczem (bez marży) – prognoza łączona prawie się z nimi pokrywa. Tylko 1X2, jak
    na żywo. Historii kursów PropLine nie ma, więc kurs = średnia „pre” z football-data.co.uk (przybliżenie).
    matches: dicty jak w run.finished_matches (date, hg, ag, odds_pre)."""
    start = iso(end_date - timedelta(weeks=weeks))
    by_day = {}
    for m in matches:
        if m["date"] < start or not m.get("odds_pre"):
            continue
        mk = market_probs(m["odds_pre"])
        pick = best_pick(mk, m["odds_pre"])
        if pick:
            by_day.setdefault(pl_day(datetime.fromisoformat(m["date"].replace("Z", "+00:00"))), []).append((m, pick))
    st = {"weeks": weeks, "days": 0, "n": 0, "won": 0, "expected": 0.0, "profit": 0.0, "odds": 0.0}
    profits = []
    for day, picks in sorted(by_day.items()):
        st["days"] += 1
        legs = sorted(picks, key=lambda x: -x[1][2])[:LEGS]
        if len(legs) < MIN_LEGS:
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
