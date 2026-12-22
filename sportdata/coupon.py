"""Kupon dnia: codziennie kilka typów o najwyższym prawdopodobieństwie, z kursami do zagrania, i uczciwe rozliczenie.

Zasady (stałe niżej, sprawdzone w backteście `backtest` na kursach sprzed meczu):
- kandydaci: mecze od teraz do końca następnego dnia (czas polski), z kursami przed meczem i prognozą,
  bez ostrzeżeń „kiedy nie ufać modelowi” (rozbieżność z kursami ≥ TRUST_GAP, mało meczów drużyny),
- rynki (od 21.12.2026, prośba właściciela: „wszystkie możliwe rynki”): każdy rynek, który ma świeży kurs polskiego
  bukmachera – 1X2, podwójna szansa (1X/12/X2), gole Over/Under (linie x,5), obie strzelą (tak/nie), a także rożne
  i kartki Over/Under, gdy polski bukmacher je wystawi (na 21.12.2026 w PropLine żaden polski ich nie ma – tylko Pinnacle),
  Szansa typu: 1X2 i podwójna szansa z prognozy łączonej; gole, BTTS, rożne, kartki = uczciwa szansa rynku (Pinnacle
  bez marży, a gdy jej brak – para kursów PL bez marży). Model służy tu do kontroli: typ odpada, gdy model i rynek
  różnią się o ≥ TRUST_GAP (jak ⚠️). Rzutów wolnych nie ma żaden dostawca danych ani kursów,
- z każdego meczu jeden typ: spośród typów z p ≥ MIN_PROB i kursem ≥ MIN_ODDS ten o najlepszym iloczynie szansa × kurs
  (przy wielu rynkach sam najwyższy p wybierałby zawsze „najbezpieczniejszy” typ po minimalnym kursie, a iloczyn
  wskazuje typ, za który bukmacher płaci najuczciwiej),
- na kupon trafia LEGS typów o najlepszym iloczynie szansa × kurs; gdy przechodzi tylko jeden mecz,
  kupon ma jeden typ (od 9.12.2026, wcześniej brak kuponu), ale dopiero od SINGLE_FROM_HOUR czasu polskiego – rano
  czekamy, czy świeże kursy nie dołożą kolejnych meczów (kupon raz zapisany się nie zmienia); 0 typów → brak kuponu,
- kurs = najlepszy ŚWIEŻY kurs polskiego bukmachera z PropLine (≤ value.FRESH_MAX_AGE_H godzin, z nazwą bukmachera),
  czyli taki, jaki naprawdę da się zagrać; mecz bez świeżego kursu PL (np. Ekstraklasa) nie trafia na kupon.
  Typy mogą pochodzić od różnych bukmacherów – przy każdym typie widać, u którego.
Kupon zapisujemy raz dziennie i potem już go nie zmieniamy – wynik liczy się uczciwie, bez poprawiania po fakcie.

Ważne: prognoza prawie pokrywa się z kursami (model niewiele dodaje do rynku), więc oczekiwany wynik kuponu jest
zwykle lekko ujemny: marża bukmachera mnoży się przez liczbę meczów. Aplikacja pokazuje to wprost."""
import math
from datetime import datetime, timedelta, timezone
from .config import iso
from . import stats as stats_mod
from .model import market_probs, market_probs2, market_for, version, TRUST_GAP, FEW_MATCHES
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
    market TEXT,                     -- 1X2 / OU (do 2026.12.4) / DC / BTTS / G (gole) / SM:rozne / SM:kartki
    pick INTEGER,                    -- 1X2: 0 = 1, 1 = X, 2 = 2; OU/G/SM: 0 = Over, 1 = Under; BTTS: 0 = tak, 1 = nie; DC: 1X/12/X2
    odds REAL, prob REAL,
    result TEXT,                     -- pending / won / lost / void
    model_version TEXT,              -- wersja modelu, która wybrała typ
    book TEXT,                       -- od 2026.12.5: polski bukmacher z kursem typu (wcześniej średnia rynku)
    line REAL,                       -- linia Over/Under (G, SM:…); OU = 2,5
    PRIMARY KEY (day, match_id)
);
"""

LABELS = {"1X2": ("1", "X", "2"), "OU": ("Over 2,5", "Under 2,5"), "DC": ("1X", "12", "X2"),
          "BTTS": ("obie strzelą: tak", "obie strzelą: nie")}
SM_NAMES = {"rozne": "rożne", "kartki": "kartki"}   # rynki statystyk (markets.py) z kursami w pl_props
STATS_VOID_DAYS = 7   # rożne/kartki: statystyki przychodzą z plików football-data.co.uk z opóźnieniem


def label(market, pick, line=None):
    """Opis typu po polsku, np. „1X (podwójna szansa)”, „Over 2,5 gola”, „Under 9,5 rożnego”."""
    ou = ("Over", "Under")[pick] if pick in (0, 1) else "?"
    ln = f"{line:.1f}".replace(".", ",") if line is not None else ""
    if market == "DC":
        return f"{LABELS['DC'][pick]} (podwójna szansa)"
    if market == "G":
        return f"{ou} {ln} goli"
    if market.startswith("SM:"):
        return f"{ou} {ln} ({SM_NAMES.get(market[3:], market[3:])})"
    return LABELS[market][pick]


def ensure(con):
    from .db import migrate
    con.executescript(SCHEMA)
    migrate(con, (("coupon_legs", ("model_version", "book", "line")),))


def pl_day(dt):
    return dt.astimezone(PL_TZ).date().isoformat()


def leg_won(market, pick, hg, ag, line=None, stats=None):
    """Czy typ trafiony: True/False, None = zwrot (linia całkowita równa wynikowi) albo brak statystyk (rożne/kartki)."""
    if market == "1X2":
        return pick == (0 if hg > ag else 1 if hg == ag else 2)
    if market == "DC":
        return (0 if hg > ag else 1 if hg == ag else 2) != (2, 1, 0)[pick]
    if market == "BTTS":
        return (hg > 0 and ag > 0) == (pick == 0)
    if market.startswith("SM:"):
        v = (stats or {}).get(market[3:])
    else:
        v = hg + ag
        line = 2.5 if market == "OU" else line
    if v is None or line is None:
        return None
    if v == line:
        return None
    return (v > line) == (pick == 0)


def best_pick(options):
    """options: [(rynek, typ, p, kurs, …)] -> typ meczu: p ≥ MIN_PROB, kurs ≥ MIN_ODDS, najlepszy iloczyn p × kurs
    (przy równym – wyższe p); None, gdy żaden nie przechodzi."""
    ok = [c for c in options if c[3] and c[3] >= MIN_ODDS and c[2] is not None and c[2] >= MIN_PROB]
    return max(ok, key=lambda c: (c[2] * c[3], c[2])) if ok else None


def choose(picks, single=True):
    """picks: [(match_id, (rynek, typ, p, kurs, …), …)] -> LEGS typów o najlepszym p × kurs (co najmniej MIN_LEGS) albo [].
    single=False: jeden typ to jeszcze za mało (rano – później mogą dojść mecze ze świeżymi kursami)."""
    picks = sorted(picks, key=lambda x: (-x[1][2] * x[1][3], -x[1][2]))[:LEGS]
    return picks if len(picks) >= (MIN_LEGS if single else max(MIN_LEGS, 2)) else []


def _pois(k, m):
    return math.exp(-m) * m ** k / math.factorial(k)


def goals_over(line, eh, ea):
    """P(suma goli > line) dla linii x,5 z dwóch niezależnych rozkładów Poissona (sam model, jak p_over25)."""
    n = int(line)
    return 1 - sum(_pois(i, eh) * _pois(j, ea) for i in range(n + 1) for j in range(n + 1 - i))


def options(con, r, ref, books, now, stat_exp=None):
    """Wszystkie typy meczu z kursem PL: [(rynek, typ, p, kurs, linia, bukmacher)].
    r: wiersz predictions; ref/books: 1X2 z value.reference; stat_exp: {"rozne": oczekiwana suma, …} z stat_predictions."""
    out = []
    p = [r["p_home"], r["p_draw"], r["p_away"]]
    if ref:
        out += [("1X2", i, p[i], ref[i], None, value_mod.book_name(books[i])) for i in range(3)]
    since = (now - timedelta(hours=value_mod.FRESH_MAX_AGE_H)).isoformat(timespec="seconds")
    try:
        props = con.execute("SELECT * FROM pl_props WHERE match_id=? AND updated_at >= ?", (r["match_id"], since)).fetchall()
    except Exception:   # baza bez rynków dodatkowych
        props = []
    pair = {(x["market"], x["line"], x["side"]): x["pl"] for x in props}

    def fair_of(x):
        if x["fair"] is not None:
            return x["fair"]
        a, b = x["pl"], pair.get((x["market"], x["line"], 1 - x["side"]))
        return market_probs2([a, b])[0] if a and b else None

    for x in props:
        if not x["pl"]:
            continue   # brak kursu polskiego bukmachera (np. rożne i kartki – tylko Pinnacle)
        bk = value_mod.book_name(x["book"])
        mk, side, line = x["market"], x["side"], x["line"]
        if mk == "dc":
            out.append(("DC", side, [p[0] + p[1], p[0] + p[2], p[1] + p[2]][side], x["pl"], None, bk))
            continue
        if mk != "btts" and abs(line % 1 - 0.5) > 1e-9:
            continue   # linie całkowite i ćwiartkowe (zwrot przy równym wyniku) pomijamy
        fair = fair_of(x)
        if fair is None:
            continue
        if mk == "btts":
            m = r["p_btts"]
            model = None if m is None else (m if side == 0 else 1 - m)
            code = "BTTS"
        elif mk == "gole":
            model = None
            if r["exp_home"] is not None:
                o = goals_over(line, r["exp_home"], r["exp_away"])
                model = o if side == 0 else 1 - o
            code = "G"
        elif mk in SM_NAMES:
            model = None
            e = (stat_exp or {}).get(mk)
            if e:
                from . import markets as markets_mod
                o = markets_mod.p_over(line, e, markets_mod.MARKETS[mk]["r"])
                model = o if side == 0 else 1 - o
            code = "SM:" + mk
        else:
            continue
        if model is not None and abs(model - fair) >= TRUST_GAP:
            continue   # model i rynek się rozjeżdżają – jak ⚠️, typ odpada
        out.append((code, side, fair, x["pl"], None if mk == "btts" else line, bk))
    return out


def candidates(con, model, now, book, ou_w=None):
    """Typy z meczów od teraz do końca dnia kuponu (dziś, czas polski), bez meczów z ostrzeżeniem, ze świeżym kursem PL:
    [(id meczu, (rynek, typ, p, kurs), bukmacher, linia)]. `ou_w` zostaje dla zgodności."""
    pls = propline.latest(con)
    end = datetime.fromisoformat(pl_day(now)).replace(tzinfo=PL_TZ) + timedelta(days=1)   # od 5.12.2026 tylko mecze dnia kuponu (jak w backteście)
    used = {r[0] for r in con.execute("""SELECT l.match_id FROM coupon_legs l JOIN coupons c ON c.day=l.day
                                         WHERE c.status='pending'""")}
    try:
        sexp = {r["match_id"]: dict(r) for r in con.execute("SELECT * FROM stat_predictions")}
    except Exception:
        sexp = {}
    out = []
    for r in con.execute("""SELECT m.id, m.home_id, m.away_id, p.* FROM matches m JOIN predictions p ON p.match_id=m.id
                            WHERE m.status IN ('SCHEDULED','TIMED') AND m.utc_date > ? AND m.utc_date < ?""",
                         (iso(now + timedelta(minutes=LEAD_MIN)), iso(end.astimezone(timezone.utc)))):
        o = book.get(r["id"]) or {}
        ref, books = value_mod.reference(pls.get(r["id"]), now)
        mk, _ = market_for(o.get("pre"), pls.get(r["id"]), now)   # rynek do ostrzeżenia: świeży Pinnacle albo średnia
        if r["id"] in used or not mk:
            continue
        raw = [r["m_home"], r["m_draw"], r["m_away"]] if r["m_home"] is not None else [r["p_home"], r["p_draw"], r["p_away"]]
        if max(abs(a - b) for a, b in zip(raw, mk)) >= TRUST_GAP:
            continue
        if min(model.n_matches.get(r["home_id"], 0), model.n_matches.get(r["away_id"], 0)) < FEW_MATCHES:
            continue
        pick = best_pick(options(con, r, ref, books, now, sexp.get(r["id"])))
        if pick:
            out.append((r["id"], pick[:4], pick[5], pick[4]))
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
    for mid, (market, pick, p, o), *extra in legs:
        bk, line = (list(extra) + [None, None])[:2]
        odds *= o
        prob *= p
        con.execute("""INSERT OR REPLACE INTO coupon_legs (day, match_id, market, pick, odds, prob, result, model_version,
                                                           book, line) VALUES (?,?,?,?,?,?, 'pending', ?, ?, ?)""",
                    (day, mid, market, pick, o, p, version(), bk, line))
    con.execute("INSERT OR REPLACE INTO coupons (day, created_at, status, odds, prob) VALUES (?,?, 'pending', ?, ?)",
                (day, stamp, odds, prob))
    con.commit()
    return f"{day}: {len(legs)} {'typ' if len(legs) == 1 else 'typy'}, kurs {odds:.2f}, szansa {prob:.0%}"


def settle(con, now):
    """Rozlicza typy i kupony po wynikach z bazy. Zwraca liczbę rozliczonych (albo poprawionych) kuponów.

    Zwrot (void) bez wyniku dopiero `VOID_DAYS` dni po terminie meczu – także gdy mecz ma status przełożony/odwołany
    albo chwilowo nie ma go w tabeli matches (wtedy liczy się dzień kuponu). Do 22.12.2026 zwrot był od razu, przez co
    19.12 i 21.12 przegrane typy (mecz na chwilę zniknął z bazy, potem wrócił z wynikiem) dały „wygrane” kupony.
    Typ zwrócony bez wyniku jest rozliczany ponownie, gdy wynik meczu się pojawi; kupon jest wtedy liczony od nowa."""
    ensure(con)
    sql = """SELECT l.day, l.match_id, l.market, l.pick, l.line, l.result, m.status, m.home_goals hg,
                    m.away_goals ag, m.utc_date FROM coupon_legs l LEFT JOIN matches m ON m.id=l.match_id
             WHERE l.result=?"""
    pending = con.execute(sql, ("pending",)).fetchall()
    voided = [l for l in con.execute(sql, ("void",)).fetchall()
              if l["status"] in ("FINISHED", "AWARDED") and l["hg"] is not None]
    stats = None
    if any(l["market"].startswith("SM:") for l in pending + voided):
        from . import markets as markets_mod
        stats = markets_mod.by_match(con)
    resettled = set()
    for leg in voided:   # wynik doszedł po zwrocie: rozlicz typ jeszcze raz (równy wynik na linii całkowitej zostaje zwrotem)
        w = leg_won(leg["market"], leg["pick"], leg["hg"], leg["ag"], leg["line"], (stats or {}).get(leg["match_id"]))
        if w is not None:
            con.execute("UPDATE coupon_legs SET result=? WHERE day=? AND match_id=?",
                        ("won" if w else "lost", leg["day"], leg["match_id"]))
            resettled.add(leg["day"])
    cutoff = now - timedelta(days=VOID_DAYS)
    for leg in pending:
        res = None
        if leg["status"] in ("FINISHED", "AWARDED") and leg["hg"] is not None:
            w = leg_won(leg["market"], leg["pick"], leg["hg"], leg["ag"], leg["line"], (stats or {}).get(leg["match_id"]))
            if w is not None:
                res = "won" if w else "lost"
            elif not leg["market"].startswith("SM:") or (stats or {}).get(leg["match_id"]) or \
                    (leg["utc_date"] or "") < iso(now - timedelta(days=STATS_VOID_DAYS)):
                res = "void"   # równy wynik na linii całkowitej albo brak statystyk 7 dni po meczu
        elif leg["utc_date"] is not None and leg["utc_date"] < iso(cutoff):
            res = "void"   # mecz bez wyniku (przełożony, odwołany) 3 dni po terminie
        elif leg["utc_date"] is None and (leg["day"] or "") < cutoff.date().isoformat():
            res = "void"   # meczu nie ma w bazie, a od dnia kuponu minęły 3 dni
        if res:
            con.execute("UPDATE coupon_legs SET result=? WHERE day=? AND match_id=?", (res, leg["day"], leg["match_id"]))
    done = 0
    days = {c["day"] for c in con.execute("SELECT day FROM coupons WHERE status='pending'")} | resettled
    for day in sorted(days):
        legs = con.execute("SELECT result, odds FROM coupon_legs WHERE day=?", (day,)).fetchall()
        rs = [l["result"] for l in legs]
        if "lost" in rs:
            status = "lost"
        elif "pending" in rs:
            continue
        else:
            status = "won" if "won" in rs else "void"
        con.execute("UPDATE coupons SET status=?, settled_at=? WHERE day=?",
                    (status, now.isoformat(timespec="seconds"), day))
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
                                  "line": l.get("line"), "label": label(l["market"], l["pick"], l.get("line")), "odds": l["odds"], "prob": l["prob"],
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
    prawdopodobieństwa z kursów przed meczem (bez marży) – prognoza łączona prawie się z nimi pokrywa. Rynki: 1X2
    i Over/Under 2,5 – tylko te mają historię kursów (pliki football-data.co.uk); podwójnej szansy, BTTS, innych linii goli,
    rożnych i kartek historii kursów nie ma. Kurs = średnia „pre” (przybliżenie, PropLine nie ma historii).
    matches: dicty jak w run.finished_matches (date, hg, ag, odds_pre)."""
    start = iso(end_date - timedelta(weeks=weeks))
    by_day = {}
    for m in matches:
        if m["date"] < start or not m.get("odds_pre"):
            continue
        mk = market_probs(m["odds_pre"])
        opts = [("1X2", i, mk[i], m["odds_pre"][i]) for i in range(3)]
        if m.get("ou_pre") and all(m["ou_pre"]):
            ou = market_probs2(m["ou_pre"])
            opts += [("OU", i, ou[i], m["ou_pre"][i]) for i in range(2)]
        pick = best_pick(opts)
        if pick:
            by_day.setdefault(pl_day(datetime.fromisoformat(m["date"].replace("Z", "+00:00"))), []).append((m, pick))
    st = {"weeks": weeks, "days": 0, "n": 0, "won": 0, "expected": 0.0, "profit": 0.0, "odds": 0.0}
    profits = []
    for day, picks in sorted(by_day.items()):
        st["days"] += 1
        legs = sorted(picks, key=lambda x: (-x[1][2] * x[1][3], -x[1][2]))[:LEGS]
        if len(legs) < MIN_LEGS:
            continue
        odds = prob = 1.0
        ok = True
        for m, (market, pick, p, o) in legs:
            odds *= o
            prob *= p
            ok = ok and bool(leg_won(market, pick, m["hg"], m["ag"]))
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
