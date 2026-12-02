"""Typy value: zapis w chwili pojawienia się (przed meczem), bilans „na żywo” i status „BRAK ZAKŁADU”.

Value = prognoza łączona × kurs odniesienia × 0,88 (podatek 12%) − 1 ≥ VALUE_EDGE (2%), czyli zysk po podatku. Kurs odniesienia to średni kurs rynku (VALUE_ODDS),
a gdy go brak – kurs „pre” (też średnia rynku; Pinnacle tylko, gdy plik go ma). Raz zapisany typ się nie zmienia, nawet gdy kurs później spadnie:
tak wygląda prawdziwa gra, a bilans nie jest poprawiany po fakcie.

Brak zakładu to prawidłowy wynik: `status` mówi przy każdym nadchodzącym meczu, dlaczego zakładu nie ma
(brak kursów albo za mała przewaga po podatku)."""
from datetime import timedelta
from . import odds as odds_mod, stats
from .config import UPCOMING_DAYS, iso
from .model import value_bet, outcome, version, VALUE_EDGE, TAX


def reference(o):
    """Kursy [1, X, 2] do value: średni kurs rynku, a gdy go brak – kurs „pre”."""
    o = o or {}
    return o.get("avg") or o.get("pre")


def track(con, now):
    book = odds_mod.by_match(con)
    rows = con.execute("""SELECT p.* FROM predictions p JOIN matches m ON m.id=p.match_id
                          WHERE m.status IN ('SCHEDULED','TIMED') AND m.utc_date > ? AND m.utc_date < ?""",
                       (iso(now), iso(now + timedelta(days=UPCOMING_DAYS)))).fetchall()
    stamp = now.isoformat(timespec="seconds")
    new = 0
    for p in rows:
        o = book.get(p["match_id"]) or {}
        ref = reference(o)
        v = value_bet([p["p_home"], p["p_draw"], p["p_away"]], ref, VALUE_EDGE, TAX)
        if not v:
            continue
        i = v[0]
        cur = con.execute("""INSERT OR IGNORE INTO value_bets (match_id, created_at, pick, prob, odds, odds_max, ev,
                                                               model_version) VALUES (?,?,?,?,?,?,?,?)""",
                          (p["match_id"], stamp, i, [p["p_home"], p["p_draw"], p["p_away"]][i], ref[i],
                           (o.get("best") or ref)[i], v[1], p["model_version"] or version()))
        new += cur.rowcount
    con.commit()
    return f"{new} nowych typów value"


def status(probs, ref, saved=None):
    """Czy grać i dlaczego: {"bet": True/False, "why": kod, "ev": najlepszy zysk po podatku, "i": wynik}.
    `saved` = typ zapisany wcześniej w value_bets (raz zapisany zostaje, nawet gdy kurs potem spadł)."""
    if saved:
        return {"bet": True, "why": "value", "i": saved["pick"], "ev": saved["ev"]}
    if not ref or not probs:
        return {"bet": False, "why": "brak_kursow"}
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
                                  "odds_max": r["odds_max"], "ev": r["ev"],
                                  "res": None if not done else (1 if won else 0),
                                  "score": f"{r['hg']}:{r['ag']}" if done else None})
    out["stats"] = stats.bets(profits[::-1])
    hit = stats.wilson(out["hits"], out["n"])
    out["hit_ci"] = hit and [hit["lo"], hit["hi"]]
    return out
