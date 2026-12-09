"""Wirtualny dziennik typów (bez pieniędzy): czy „nieszablonowe” sposoby typowania mają przewagę na żywo.

Wynik testu z 1.12.2026 na archiwum football-data.co.uk 2019–26 (43 tys. meczów z kursami Pinnacle): jedyna przewaga,
która trzymała się poza próbą, to najlepszy kurs rynku wyższy od uczciwej ceny (CLV ok. +2,5%). Ale to szczyt wielu,
głównie zagranicznych bukmacherów, a w Polsce dochodzi 12% podatku od stawki. Dziennik sprawdza to na żywo, zanim
ktokolwiek postawi prawdziwe pieniądze. Decyzja po DECISION_N rozliczonych typach danego sposobu.

Sposoby typowania (każdy zapisuje najwyżej jeden typ na mecz, w chwili pojawienia się, i potem go nie zmienia):
- „shop” – najlepszy kurs (MaxH…) × uczciwa szansa − 1 ≥ EDGE. Uczciwa szansa = kurs „pre” bez marży (metoda
  potęgowa): Pinnacle, gdy plik go ma, inaczej średnia rynku (w 2026/27 pliki nie mają Pinnacle).
- „korekta” – rynek odwrócony: szanse ze średniej rynku poprawione o stałe błędy rynku (niedoszacowane remisy,
  przeszacowani outsiderzy; parametry KOREKTA dopasowane na archiwum 2019–26), też × najlepszy kurs.

- „pl” – najlepszy kurs POLSKICH bukmacherów (STS, Fortuna, Superbet, LV BET, Totalbet; PropLine, od 1.12.2026)
  × uczciwa szansa z Pinnacle bez marży − 1 ≥ EDGE. CLV wobec ostatniego odczytu Pinnacle przed meczem
  (przebieg 2× dziennie, więc to przybliżenie zamknięcia). Tylko ligi, które PropLine obejmuje (bez Ekstraklasy).

Rozliczenie: stawka 1 j. Wynik „po podatku” = gra u polskiego bukmachera, który pobiera 12% od stawki
(wygrana = 0,88 × kurs). CLV = kurs × szansa z kursów zamknięcia bez marży − 1 (zamknięcie = średnia rynku)."""
import math
from datetime import timedelta
from . import odds as odds_mod, stats
from .sources import propline
from .config import UPCOMING_DAYS, iso
from .model import market_probs, outcome, TAX   # TAX = 0,12: polski podatek od gier, 12% od stawki
EDGE = 0.02           # minimalna przewaga najlepszego kursu nad uczciwą ceną
MAX_ODDS = 5.0        # wyżej (outsiderzy) „value” w archiwum było złudzeniem: ROI −41% przy kursach > 8
DECISION_N = 500      # tyle rozliczonych typów przed decyzją o prawdziwych pieniądzach
STRATEGIES = {"shop": "Najlepszy kurs vs uczciwa cena", "korekta": "Rynek + korekta × najlepszy kurs",
              "pl": "Polski bukmacher vs Pinnacle"}
Z_VERDICT = stats.z_bonferroni(len(STRATEGIES))   # 3 sposoby → z = 2,39 zamiast 1,96
# niższe ligi (osobna poprawka remisów/gości w korekcie)
LOW_TIER = {"ELC", "D2", "I2", "SP2", "F2", "E2", "E3"}
# logit-korekta szans średniej rynku (proporcjonalnie bez marży): z_k = a_k + b_k·ln p_k + c_k·niższa_liga, softmax.
# Dopasowanie na 48 tys. meczów 2019–26; w teście 2023–26 log-loss −0,0010 ± 0,0006 względem samej średniej.
KOREKTA = {"a": (0.0, 0.3725, 0.1176), "b": (1.076, 1.2899, 1.159), "c": (0.0, -0.0772, -0.0253)}


def net(odds):
    """Kurs po podatku: na 1 j. stawki gra 0,88 j."""
    return odds * (1 - TAX)


def corrected(avg, comp):
    """Szanse 1/X/2 z kursów średnich po korekcie stałych błędów rynku."""
    if not avg or any(not o or o <= 1 for o in avg):
        return None
    inv = [1 / o for o in avg]
    p = [v / sum(inv) for v in inv]
    low = 1.0 if comp in LOW_TIER else 0.0
    z = [KOREKTA["a"][k] + KOREKTA["b"][k] * math.log(p[k]) + KOREKTA["c"][k] * low for k in range(3)]
    mx = max(z)
    e = [math.exp(v - mx) for v in z]
    return [v / sum(e) for v in e]


def picks(o, comp):
    """{sposób: (wynik 0/1/2, szansa, kurs najlepszy, przewaga)} dla jednego meczu (kursy z odds.by_match)."""
    o = o or {}
    best = o.get("best")
    if not best or any(not x or x <= 1 for x in best):
        return {}
    probs = {"shop": market_probs(o.get("pre")), "korekta": corrected(o.get("avg") or o.get("pre"), comp)}
    out = {}
    for s, p in probs.items():
        if not p:
            continue
        ev = [p[k] * best[k] - 1 if best[k] < MAX_ODDS else -1 for k in range(3)]
        i = max(range(3), key=lambda k: ev[k])
        if ev[i] >= EDGE:
            out[s] = (i, p[i], best[i], ev[i])
    return out


def pick_pl(pl):
    """(wynik, uczciwa szansa, najlepszy kurs PL, przewaga brutto, bukmacher) albo None – kursy z propline.latest."""
    if not pl or not pl.get("best") or not pl.get("fair"):
        return None
    if pl.get("fair_at") and pl["fair_at"] != pl.get("updated_at"):
        return None   # Pinnacle z wcześniejszego odczytu niż kursy PL – porównanie nie byłoby uczciwe
    best, fair = pl["best"], pl["fair"]
    ev = [fair[k] * best[k] - 1 if best[k] < MAX_ODDS else -1 for k in range(3)]
    i = max(range(3), key=lambda k: ev[k])
    return (i, fair[i], best[i], ev[i], pl["book"][i]) if ev[i] >= EDGE else None


def track(con, now):
    """Zapis typów dla meczów, które jeszcze się nie zaczęły (raz zapisany typ się nie zmienia)."""
    book = odds_mod.by_match(con)
    rows = con.execute("""SELECT id, competition FROM matches WHERE status IN ('SCHEDULED','TIMED')
                          AND utc_date > ? AND utc_date < ?""",
                       (iso(now), iso(now + timedelta(days=UPCOMING_DAYS)))).fetchall()
    stamp = now.isoformat(timespec="seconds")
    plb = propline.latest(con)
    new = 0
    for r in rows:
        pk = pick_pl(plb.get(r["id"]))
        if pk:
            cur = con.execute("""INSERT OR IGNORE INTO journal (match_id, strategy, created_at, pick, prob, odds, ev, src)
                                 VALUES (?,?,?,?,?,?,?,?)""", (r["id"], "pl", stamp, *pk))
            new += cur.rowcount
        o = book.get(r["id"]) or {}
        for s, (i, p, odd, ev) in picks(o, r["competition"]).items():
            cur = con.execute("""INSERT OR IGNORE INTO journal (match_id, strategy, created_at, pick, prob, odds, ev, src)
                                 VALUES (?,?,?,?,?,?,?,?)""", (r["id"], s, stamp, i, p, odd, ev, o.get("src")))
            new += cur.rowcount
    con.commit()
    return f"{new} nowych typów w wirtualnym dzienniku"


def _settle(pick, odd, hg, ag, closing, fair=None):
    """(zysk brutto, zysk po podatku, CLV brutto | None) jednego typu; `fair` = gotowe szanse zamknięcia bez marży."""
    won = outcome(hg, ag) == pick
    fair = fair or market_probs(closing)
    clv = odd * fair[pick] - 1 if fair else None
    return (odd - 1 if won else -1.0), (net(odd) - 1 if won else -1.0), clv, won


def _report(gross, after_tax, clvs, hits):
    n = len(gross)
    c = stats.mean_ci(clvs) if clvs else None
    # do werdyktu: przedział skorygowany na liczbę sposobów typowania testowanych naraz (Bonferroni)
    adj = stats.mean_ci(clvs, Z_VERDICT) if clvs else None
    return {"n": n, "hits": hits, "gross": stats.bets(gross), "net": stats.bets(after_tax),
            "clv": c and c["mean"], "clv_lo": c and c["lo"], "clv_hi": c and c["hi"], "clv_n": len(clvs),
            "clv_lo_adj": adj and adj["lo"],
            # CLV po podatku: ten sam kurs pomniejszony o 12% (wymaga przewagi brutto ok. +13,6%, by wyjść na zero)
            "clv_net": c and (1 + c["mean"]) * (1 - TAX) - 1}


def verdict(r):
    """Werdykt po DECISION_N typach: tylko CLV po podatku z całym przedziałem powyżej zera daje „tak”.
    Przedział jest szerszy niż 95% (korekta Bonferroniego na len(STRATEGIES) sposobów), bo testujemy kilka sposobów
    naraz i bez korekty któryś łatwo „wygrałby” przypadkiem."""
    if r["n"] < DECISION_N:
        return "wait"
    lo = r.get("clv_lo_adj", r["clv_lo"])
    return "go" if lo is not None and (1 + lo) * (1 - TAX) - 1 > 0 else "stop"


def summary(con, limit=15):
    """Bilans na żywo dla każdego sposobu typowania + ostatnie typy."""
    book = odds_mod.by_match(con)
    plb = propline.latest(con)
    acc = {s: ([], [], [], 0) for s in STRATEGIES}
    pending = {s: 0 for s in STRATEGIES}
    recent = []
    for r in con.execute("""SELECT j.*, m.status, m.home_goals hg, m.away_goals ag, m.utc_date, m.home_id, m.away_id,
                                   m.competition FROM journal j JOIN matches m ON m.id=j.match_id
                            ORDER BY m.utc_date""").fetchall():
        done = r["status"] == "FINISHED" and r["hg"] is not None
        res = None
        if done:
            if r["strategy"] == "pl":   # zamknięcie = ostatni odczyt Pinnacle przed meczem
                g, nt, clv, won = _settle(r["pick"], r["odds"], r["hg"], r["ag"], None,
                                          (plb.get(r["match_id"]) or {}).get("fair"))
            else:
                g, nt, clv, won = _settle(r["pick"], r["odds"], r["hg"], r["ag"], (book.get(r["match_id"]) or {}).get("closing"))
            a = acc.setdefault(r["strategy"], ([], [], [], 0))
            a[0].append(g); a[1].append(nt)
            if clv is not None:
                a[2].append(clv)
            acc[r["strategy"]] = (a[0], a[1], a[2], a[3] + won)
            res = 1 if won else 0
        else:
            pending[r["strategy"]] = pending.get(r["strategy"], 0) + 1
        recent.append({"date": r["utc_date"], "comp": r["competition"], "home": r["home_id"], "away": r["away_id"],
                       "s": r["strategy"], "book": r["src"] if r["strategy"] == "pl" else None, "pick": r["pick"], "prob": r["prob"], "odds": r["odds"], "ev": r["ev"],
                       "res": res, "score": f"{r['hg']}:{r['ag']}" if done else None})
    out = {"target": DECISION_N, "tax": TAX, "z_verdict": round(Z_VERDICT, 2), "edge": EDGE, "max_odds": MAX_ODDS, "names": STRATEGIES, "by": {},
           "recent": recent[::-1][:limit], "pl_scan": scan(plb),
           "pl_books": propline.PL_BOOKS}
    for s in STRATEGIES:
        g, nt, clvs, hits = acc[s]
        rep = _report(g, nt, clvs, hits)
        rep["pending"] = pending.get(s, 0)
        rep["verdict"] = verdict(rep)
        out["by"][s] = rep
    return out


def scan(plb):
    """Jak często najlepszy polski kurs bije uczciwą cenę Pinnacle – na wszystkich meczach z oboma kursami,
    nie tylko na typach. Ostatni odczyt przed meczem (dla rozegranych ≈ zamknięcie)."""
    margins, gross, net_pos, gross_pos = [], [], 0, 0
    for o in plb.values():
        if not o.get("best") or not o.get("fair"):
            continue
        b, f = o["best"], o["fair"]
        margins.append(sum(1 / x for x in b) - 1)          # marża „najlepszego z polskich” (suma 1/kurs − 1)
        e = max(f[k] * b[k] - 1 for k in range(3))
        gross.append(e)
        gross_pos += e > 0
        net_pos += (1 + e) * (1 - TAX) - 1 > 0
    n = len(gross)
    if not n:
        return {"n": 0}
    return {"n": n, "margin": sum(margins) / n, "max_edge": sum(gross) / n,
            "gross_pos": gross_pos / n, "net_pos": net_pos / n}


def backtest(con):
    """Te same reguły na rozegranych meczach z bazy (kurs „pre” i najlepszy z chwili zebrania pliku) –
    tylko orientacyjnie, żeby było z czym porównać dziennik na żywo."""
    book = odds_mod.by_match(con)
    acc = {s: ([], [], [], 0) for s in STRATEGIES}
    for m in con.execute("""SELECT id, competition, home_goals hg, away_goals ag FROM matches
                            WHERE status='FINISHED' AND home_goals IS NOT NULL ORDER BY utc_date""").fetchall():
        o = book.get(m["id"])
        if not o:
            continue
        for s, (i, p, odd, ev) in picks(o, m["competition"]).items():
            g, nt, clv, won = _settle(i, odd, m["hg"], m["ag"], o.get("closing"))
            a = acc[s]
            a[0].append(g); a[1].append(nt)
            if clv is not None:
                a[2].append(clv)
            acc[s] = (a[0], a[1], a[2], a[3] + won)
    return {s: _report(*acc[s]) for s in STRATEGIES}
