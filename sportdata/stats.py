"""Proste statystyki do raportów: przedziały ufności i maksymalny drawdown (czysty Python, bez numpy).

Po co: przy kilkudziesięciu czy kilkuset zakładach wynik w dużej mierze jest przypadkiem. Przedział ufności 95%
mówi, w jakim zakresie „prawdziwy” wynik na zakład może leżeć; gdy obejmuje zero, nie wiadomo nawet, czy jest
zysk, czy strata. Maksymalny drawdown to największy spadek bilansu od szczytu – tyle trzeba było przetrwać."""
import math

Z95 = 1.96


def z_bonferroni(k, alpha=0.05):
    """z dla przedziału dwustronnego przy k testach naraz (korekta Bonferroniego: alfa / k na każdy test).
    k = 1 → 1,96; k = 3 → 2,39. Bez korekty przy 3 sposobach typowania szansa, że któryś „przejdzie” przez
    przypadek, to ok. 14% zamiast 5%."""
    from statistics import NormalDist
    return NormalDist().inv_cdf(1 - alpha / (2 * max(1, k)))


def mean_ci(values, z=Z95):
    """Średnia i przedział ufności 95% (przybliżenie normalne; przy n < 2 bez przedziału)."""
    n = len(values)
    if not n:
        return None
    m = sum(values) / n
    if n < 2:
        return {"n": n, "mean": m, "lo": None, "hi": None}
    sd = math.sqrt(sum((v - m) ** 2 for v in values) / (n - 1))
    half = z * sd / math.sqrt(n)
    return {"n": n, "mean": m, "lo": m - half, "hi": m + half}


def wilson(k, n, z=Z95):
    """Przedział ufności 95% dla odsetka k/n (Wilson – działa też przy małych n i skrajnych odsetkach)."""
    if not n:
        return None
    p = k / n
    den = 1 + z * z / n
    c = (p + z * z / (2 * n)) / den
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / den
    return {"n": n, "p": p, "lo": max(0.0, c - half), "hi": min(1.0, c + half)}


def max_drawdown(profits):
    """Największy spadek skumulowanego bilansu od wcześniejszego szczytu (w jednostkach stawki, liczba ≥ 0).
    profits: wyniki kolejnych zakładów w kolejności czasu."""
    peak = cum = dd = 0.0
    for x in profits:
        cum += x
        peak = max(peak, cum)
        dd = max(dd, peak - cum)
    return dd


def bets(profits):
    """Podsumowanie serii zakładów (stawka 1 j., w kolejności czasu): liczba, wynik, ROI z przedziałem 95%,
    maksymalny drawdown i najdłuższa seria przegranych."""
    n = len(profits)
    if not n:
        return {"n": 0, "profit": 0.0, "roi": None, "roi_lo": None, "roi_hi": None, "max_dd": 0.0, "lose_streak": 0}
    ci = mean_ci(profits)
    streak = best = 0
    for x in profits:
        streak = streak + 1 if x < 0 else 0
        best = max(best, streak)
    # przy stawce 1 j. nie da się stracić więcej niż 100% – dolna granica przybliżenia normalnego jest przycinana
    lo = None if ci["lo"] is None else max(ci["lo"], -1.0)
    return {"n": n, "profit": sum(profits), "roi": ci["mean"], "roi_lo": lo, "roi_hi": ci["hi"],
            "max_dd": max_drawdown(profits), "lose_streak": best}


def paired_diff(a, b):
    """Różnica średnich dla par (np. log-loss modelu − log-loss rynku na tych samych meczach) z przedziałem 95%.
    Ujemna różnica z całym przedziałem poniżej zera = model pewnie lepszy."""
    return mean_ci([x - y for x, y in zip(a, b)])
