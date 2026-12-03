"""Typy value: zapis w chwili pojawienia się (przed meczem), bilans „na żywo” i status „BRAK ZAKŁADU”.

Value = prognoza łączona × kurs odniesienia × 0,88 (podatek 12%) − 1 ≥ VALUE_EDGE (2%), czyli zysk po podatku.
Kurs odniesienia (od wersji 2026.12.5) = najlepszy kurs POLSKIEGO bukmachera (STS, Fortuna, Superbet, LV BET, Totalbet)
z ostatniego odczytu PropLine (tabela pl_odds), nie starszego niż FRESH_MAX_AGE_H godzin. Gdy świeżego kursu nie ma
(np. Ekstraklasa, 2. Bundesliga, brak klucza PropLine), value się nie liczy – „BRAK ZAKŁADU: brak świeżych kursów”.
Powód (backtest 3.12.2026, archiwum 19,8 tys. meczów): prognoza łączona ze świeżym Pinnacle × stara średnia „pre”
(zbierana we wtorek/piątek) dawała w backteście 523 „value” i +11%, ale to kursy, których zwykle już nie ma – rynek
zdążył się przesunąć. Value liczymy też tylko wtedy, gdy prognoza łączona zawiera świeży Pinnacle
(predictions.mkt_src = „pinnacle”): sam model bez rynku (np. puchary bez kursów) przeciw kursom PL dawał na bazie
3.12.2026 18 „value” na outsiderach (do +57%), a model jest wyraźnie słabszy od rynku. Raz zapisany typ się nie zmienia, nawet gdy kurs później spadnie: tak wygląda prawdziwa gra,
a bilans nie jest poprawiany po fakcie.

Brak zakładu to prawidłowy wynik: `status` mówi przy każdym nadchodzącym meczu, dlaczego zakładu nie ma
(brak kursów albo za mała przewaga po podatku)."""
from datetime import timedelta
from . import stats
from .config import UPCOMING_DAYS, iso
from .model import value_bet, outcome, version, VALUE_EDGE, TAX, PINNACLE_MAX_AGE_H, _dt
from .sources import propline

FRESH_MAX_AGE_H = PINNACLE_MAX_AGE_H   # odczyt PropLine starszy niż 36 h nie jest już „świeży”


def fresh(pl, now, max_age_h=FRESH_MAX_AGE_H):
    """Wpis z propline.latest() z pełnym najlepszym kursem PL, nie starszy niż max_age_h godzin; inaczej None."""
    if not pl or not pl.get("best") or not pl.get("updated_at") or now is None:
        return None
    age_h = (now - _dt(pl["updated_at"])).total_seconds() / 3600
    return pl if 0 <= age_h <= max_age_h else None


def reference(pl, now):
    """(kursy [1, X, 2], bukmacherzy [1, X, 2]) do value: najlepszy świeży kurs polskiego bukmachera; inaczej (None, None)."""
    f = fresh(pl, now)
    return (f["best"], f.get("book") or [None] * 3) if f else (None, None)


def book_name(key):
    return propline.PL_BOOKS.get(key, key) if key else None


def track(con, now):
    pls = propline.latest(con)
    rows = con.execute("""SELECT p.* FROM predictions p JOIN matches m ON m.id=p.match_id
                          WHERE m.status IN ('SCHEDULED','TIMED') AND m.utc_date > ? AND m.utc_date < ?""",
                       (iso(now), iso(now + timedelta(days=UPCOMING_DAYS)))).fetchall()
    stamp = now.isoformat(timespec="seconds")
    new = 0
    for p in rows:
        ref, books = reference(pls.get(p["match_id"]), now)
        if p["mkt_src"] != "pinnacle":
            continue
        v = value_bet([p["p_home"], p["p_draw"], p["p_away"]], ref, VALUE_EDGE, TAX)
        if not v:
            continue
        i = v[0]
        cur = con.execute("""INSERT OR IGNORE INTO value_bets (match_id, created_at, pick, prob, odds, odds_max, ev,
                                                               model_version, book) VALUES (?,?,?,?,?,?,?,?,?)""",
                          (p["match_id"], stamp, i, [p["p_home"], p["p_draw"], p["p_away"]][i], ref[i],
                           ref[i], v[1], p["model_version"] or version(), book_name(books[i])))
        new += cur.rowcount
    con.commit()
    return f"{new} nowych typów value"


def status(probs, ref, saved=None, src="pinnacle"):
    """Czy grać i dlaczego: {"bet": True/False, "why": kod, "ev": najlepszy zysk po podatku, "i": wynik}.
    `saved` = typ zapisany wcześniej w value_bets (raz zapisany zostaje, nawet gdy kurs potem spadł);
    `src` = rynek w prognozie łączonej (predictions.mkt_src) – value tylko przy świeżym Pinnacle."""
    if saved:
        return {"bet": True, "why": "value", "i": saved["pick"], "ev": saved["ev"]}
    if not ref or not probs:
        return {"bet": False, "why": "brak_kursow"}
    if src != "pinnacle":
        return {"bet": False, "why": "brak_pinnacle"}
    ev = [q * o * (1 - TAX) - 1 for q, o in zip(probs, ref)]
    i = max(range(3), key=lambda k: ev[k])
    return {"bet": False, "why": "za_mala", "i": i, "ev": round(ev[i], 4)}


def summary(con, limit=20):
    """Bilans zapisanych typów: rozliczone (po kursie średnim i najlepszym), oczekujące, ostatnie typy."""
    out = {"n": 0, "hits": 0, "profit": 0.0, "profit_max": 0.0, "pending": 0, "recent": []}
    profits = []   # wyniki rozliczonych typów (od najnowszego) – do przedziału ufności i drawdownu
    for r in con.execute("""SELECT v.*, m.status, m.home_goals hg, m.away_goals ag, m.utc_date, m.home_id, m.away_id,
                                   m.competition FROM value_bets v JOIN matches m ON m.id=v.match_id
                            ORDER BY m.utc_date DESC"""):
        done = r["status"] == "FINISHED" and r["hg"] is not None
        won = done and outcome(r["hg"], r["ag"]) == r["pick"]
        if done:
            out["n"] += 1; out["hits"] += won
            out["profit"] += r["odds"] - 1 if won else -1
            profits.append(r["odds"] - 1 if won else -1)
            out["profit_max"] += r["odds_max"] - 1 if won else -1
        else:
            out["pending"] += 1
        if len(out["recent"]) < limit:
            out["recent"].append({"date": r["utc_date"], "comp": r["competition"], "home": r["home_id"],
                                  "away": r["away_id"], "pick": r["pick"], "prob": r["prob"], "odds": r["odds"],
                                  "odds_max": r["odds_max"], "ev": r["ev"], "book": r["book"],
                                  "res": None if not done else (1 if won else 0),
                                  "score": f"{r['hg']}:{r['ag']}" if done else None})
    out["stats"] = stats.bets(profits[::-1])
    hit = stats.wilson(out["hits"], out["n"])
    out["hit_ci"] = hit and [hit["lo"], hit["hi"]]
    return out
