"""CLV (Closing Line Value): czy kurs, po którym „zagraliśmy”, był lepszy od kursu zamknięcia.

Kurs zamknięcia (tuż przed startem) zawiera prawie wszystkie informacje rynku, więc najlepiej przewiduje wynik.
Kto regularnie dostaje kurs wyższy niż na zamknięciu, ma przewagę – i widać to po kilkudziesięciu zakładach,
a nie po tysiącach, jak w przypadku samego zysku (zysk jest bardzo „zaszumiony” przez przypadek).

CLV jednego typu = kurs wzięty × prawdopodobieństwo z kursów zamknięcia bez marży − 1.
Przykład: wzięty kurs 2,10, zamknięcie 1,95 (po zdjęciu marży ~50%) → CLV ≈ 2,10 × 0,50 − 1 = +5%.

Uwaga: kursy „przed meczem” w bazie to średnia rynku (AvgH… z football-data.co.uk, zbierana zwykle we wtorek
lub w piątek), a nie Pinnacle. Kursy zamknięcia to średnia rynku na zamknięciu (AvgCH…).

Trzy źródła typów:
- na żywo: typy value (`value_bets`), typy z kuponów (`coupon_legs`) i „lean” modelu z zapisanych prognoz
  (`predictions`: kurs z chwili prognozy w odds_*),
- backtest: „lean” modelu w teście kroczącym na meczach z kursami przed meczem i zamknięcia."""
from . import odds as odds_mod
from . import stats
from .model import market_probs, market_probs2

LEAN_GAPS = (0.02, 0.05, 0.10)   # model widzi wynik co najmniej o tyle pp wyżej niż rynek przed meczem
LEAN_GAP = 0.05                  # próg „lean” w śledzeniu na żywo


def clv(taken, closing, pick):
    """CLV typu `pick` wziętego po kursie `taken`; closing = kursy zamknięcia wszystkich wyników rynku."""
    fair = market_probs(closing) if len(closing) == 3 else market_probs2(closing)
    if not fair or not taken:
        return None
    return taken * fair[pick] - 1


def lean(model_probs, pre_fair, gap):
    """Wynik, który model widzi najwyżej ponad rynek przed meczem (indeks) albo None, gdy różnica < gap."""
    d = [a - b for a, b in zip(model_probs, pre_fair)]
    i = max(range(3), key=lambda k: d[k])
    return i if d[i] >= gap else None


def move(pre, closing, pick):
    """Ruch rynku w stronę typu (pp): prawdopodobieństwo bez marży na zamknięciu − przed meczem.
    W przeciwieństwie do CLV nie zawiera marży, więc czysto mierzy, czy rynek „poszedł za nami”."""
    a = market_probs(pre) if len(pre) == 3 else market_probs2(pre)
    b = market_probs(closing) if len(closing) == 3 else market_probs2(closing)
    return b[pick] - a[pick] if a and b else None


def summarize(rows):
    """rows: [(clv, czy kurs wzięty > kurs zamknięcia, wynik zakładu w j. albo None[, ruch rynku w pp])]
    w kolejności czasu."""
    c = [r[0] for r in rows]
    ci = stats.mean_ci(c)
    beat = stats.wilson(sum(1 for r in rows if r[1]), len(rows))
    out = {"n": len(rows), "clv": ci["mean"] if ci else None, "clv_lo": ci and ci["lo"], "clv_hi": ci and ci["hi"],
           "beat": beat["p"] if beat else None, "beat_lo": beat and beat["lo"], "beat_hi": beat and beat["hi"]}
    mv = stats.mean_ci([r[3] for r in rows if len(r) > 3 and r[3] is not None])
    if mv:
        out.update(move=mv["mean"], move_lo=mv["lo"], move_hi=mv["hi"])
    profits = [r[2] for r in rows if r[2] is not None]
    if profits:
        out["bets"] = stats.bets(profits)
    return out


def backtest_report(rows):
    """rows z model.backtest: (data, liga, model, rynek pre bez marży, kursy pre do gry, kursy zamknięcia, wynik)."""
    out = {"n_matches": len(rows), "lean": [], "all_sides": None, "leagues": {}}
    for gap in LEAN_GAPS:
        picks = []
        for _, comp, p, pre, odds, cl, r in rows:
            i = lean(p, pre, gap)
            if i is None:
                continue
            picks.append((clv(odds[i], cl, i), odds[i] > cl[i], odds[i] - 1 if i == r else -1.0,
                          move(odds, cl, i), comp))
        s = summarize([x[:4] for x in picks])
        s["gap"] = gap
        out["lean"].append(s)
        if gap == LEAN_GAP:
            by = {}
            for x in picks:
                by.setdefault(x[4], []).append(x[:4])
            out["leagues"] = {c: summarize(v) for c, v in by.items() if c is not None}
    # punkt odniesienia: wszystkie wyniki wszystkich meczów po kursie „pre” – czyli CLV bez żadnego wyboru
    every = [(clv(odds[i], cl, i), odds[i] > cl[i], None, move(odds, cl, i))
             for _, _, _, _, odds, cl, _ in rows for i in range(3)]
    out["all_sides"] = summarize(every)
    return out


def live(con, gap=LEAN_GAP):
    """CLV typów zapisanych przed meczem: value, kupony i lean modelu. Rozliczane, gdy mecz ma kurs zamknięcia."""
    book = odds_mod.by_match(con)
    groups = {"value": [], "coupon": [], "lean": []}
    waiting = {"value": 0, "coupon": 0, "lean": 0}
    recent = []

    def add(kind, mid, date, pick, taken, market="1X2", label=None, result=None):
        o = book.get(mid) or {}
        cl = o.get("closing") if market == "1X2" else o.get("ou_closing")
        if not cl or not taken:
            waiting[kind] += 1
            return
        c = clv(taken, cl, pick)
        pre = o.get("pre") if market == "1X2" else o.get("ou_pre")
        groups[kind].append((date, (c, taken > cl[pick], result, move(pre, cl, pick) if pre else None)))
        recent.append({"kind": kind, "match": mid, "date": date, "label": label, "taken": taken,
                       "closing": cl[pick], "clv": c})

    for r in con.execute("""SELECT v.match_id, v.pick, v.odds, m.utc_date, m.status, m.home_goals hg, m.away_goals ag
                            FROM value_bets v JOIN matches m ON m.id=v.match_id ORDER BY m.utc_date"""):
        res = None
        if r["status"] == "FINISHED" and r["hg"] is not None:
            won = (0 if r["hg"] > r["ag"] else 1 if r["hg"] == r["ag"] else 2) == r["pick"]
            res = r["odds"] - 1 if won else -1.0
        add("value", r["match_id"], r["utc_date"], r["pick"], r["odds"], label="1X2"[r["pick"]], result=res)
    try:
        legs = con.execute("""SELECT l.match_id, l.market, l.pick, l.odds, l.result, m.utc_date FROM coupon_legs l
                              JOIN matches m ON m.id=l.match_id ORDER BY m.utc_date""").fetchall()
    except Exception:   # baza bez tabel kuponu
        legs = []
    for r in legs:
        if r["market"] not in ("1X2", "OU"):
            continue   # kursów zamknięcia mamy tylko dla 1X2 i O/U 2,5 (pozostałe rynki kuponu bez CLV)
        res = {"won": r["odds"] - 1, "lost": -1.0}.get(r["result"])
        label = "1X2"[r["pick"]] if r["market"] == "1X2" else ("Over 2,5", "Under 2,5")[r["pick"]]
        add("coupon", r["match_id"], r["utc_date"], r["pick"], r["odds"], r["market"], label, res)
    for r in con.execute("""SELECT p.*, m.utc_date FROM predictions p JOIN matches m ON m.id=p.match_id
                            WHERE p.odds_h IS NOT NULL AND p.m_home IS NOT NULL ORDER BY m.utc_date"""):
        taken = [r["odds_h"], r["odds_d"], r["odds_a"]]
        pre = market_probs(taken)
        i = lean([r["m_home"], r["m_draw"], r["m_away"]], pre, gap) if pre else None
        if i is not None:
            add("lean", r["match_id"], r["utc_date"], i, taken[i], label="1X2"[i])
    out = {"gap": gap, "waiting": waiting}
    for k, v in groups.items():
        out[k] = summarize([x for _, x in sorted(v, key=lambda t: t[0])])
    out["recent"] = sorted(recent, key=lambda x: x["date"], reverse=True)[:15]
    return out
