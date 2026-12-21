"""Eliminacja (od 21.12.2026, pomysł właściciela „wyeliminujmy to, co się nie zdarzy”).

Z trzech wyników 1X2 skreślamy ten z najmniejszą szansą (prognoza łączona) i typujemy dwa pozostałe,
czyli podwójną szansę: skreślony 1 → X2, skreślony X → 12, skreślony 2 → 1X.

Test 21.12.2026 (archiwum football-data.co.uk 2016/17–2025/26, 20 lig, 64 379 meczów, szansa = Pinnacle
przed meczem bez marży, kurs = średnia rynku złożona z dwóch wyników, podatek 12%):
- zwykły typ (najwyższa szansa): trafność 50,4%, kurs 2,00, ROI −15%;
- eliminacja: trafność 77,8%, kurs 1,23, ROI −16% – trafność dużo wyższa, opłacalność ta sama;
- wyniki „prawie niemożliwe” zdarzają się tak często, jak mówią kursy (5–8% → 6,6%, 8–10% → 8,6%);
- gole też (Under 4,5 przy szansie ≥ 90% → 92,2%, przewidywane 92,1%);
- kupony z eliminacji: 2 typy p ≥ 88% wchodzą w 89%, ale kurs 1,05 i ROI −18%.
Na żywo 1–20.12.2026 (384 mecze): zwykły typ 50,8%, eliminacja 79,7%.
Przy podatku 12% kupon z kursem łącznym < 1 / 0,88 ≈ 1,14 przegrywa nawet po trafieniu.
"""

# trafność eliminacji na archiwum wg szansy skreślonego wyniku: (górna granica p, trafność, mecze)
HIST = [(0.08, 0.946, 2724), (0.12, 0.907, 3552), (0.16, 0.859, 5374), (0.20, 0.824, 7807),
        (0.25, 0.779, 14088), (1.01, 0.723, 30834)]
HIST_ALL = (0.778, 64379)      # wszystkie mecze archiwum
SINGLE_ALL = 0.504             # zwykły typ na tym samym archiwum
SURE = 0.12                    # „pewne skreślenia dnia”: skreślony wynik < 12% (archiwum: ok. 92% trafień, ok. 10% meczów)
GOALS_MIN = 0.90               # rynki goli w „pewnych skreśleniach”: uczciwa szansa Pinnacle ≥ 90%
SAFE_MIN_ODDS = 1.30           # „kupon pewny”: kurs łączny co najmniej tyle (podatek zjada niższe kursy)
SAFE_LEGS = 3                  # najwyżej tyle typów na kuponie pewnym
SAFE_MIN_PROB = 0.80           # typ na kupon pewny: szansa co najmniej tyle
DC_OF = {0: 2, 1: 1, 2: 0}     # skreślony wynik → podwójna szansa (indeks jak w coupon.LABELS["DC"]: 1X, 12, X2)


def struck(probs):
    """Indeks skreślonego wyniku (0 = 1, 1 = X, 2 = 2): najmniejsza szansa."""
    return min(range(3), key=lambda i: probs[i])


def hist_rate(p_low):
    """Trafność eliminacji na archiwum dla meczów z taką szansą skreślonego wyniku."""
    for hi, rate, _ in HIST:
        if p_low < hi:
            return rate
    return HIST[-1][1]


def info(probs):
    """Do danych strony: {"x": skreślony, "dc": podwójna szansa, "p": pewność, "h": trafność na historii}."""
    i = struck(probs)
    return {"x": i, "dc": DC_OF[i], "p": round(1 - probs[i], 4), "h": hist_rate(probs[i])}


def won(probs, result):
    return struck(probs) != result


def new_live():
    return {"n": 0, "hits": 0, "exp": 0.0, "single": 0, "sure_n": 0, "sure_hits": 0, "sure_exp": 0.0}


def add_live(acc, probs, result, single_hit):
    """Licznik na żywo: eliminacja vs zwykły typ w tych samych meczach."""
    i = struck(probs)
    acc["n"] += 1
    acc["hits"] += i != result
    acc["exp"] += 1 - probs[i]
    acc["single"] += bool(single_hit)
    if probs[i] < SURE:
        acc["sure_n"] += 1
        acc["sure_hits"] += i != result
        acc["sure_exp"] += 1 - probs[i]
    return acc


def meta(tax):
    return {"hist": [[hi if hi <= 1 else None, rate, n] for hi, rate, n in HIST], "hist_all": list(HIST_ALL),
            "single_all": SINGLE_ALL, "sure": SURE, "goals_min": GOALS_MIN, "safe_min_odds": SAFE_MIN_ODDS,
            "safe_legs": SAFE_LEGS, "safe_min_prob": SAFE_MIN_PROB, "break_even": round(1 / (1 - tax), 3)}
