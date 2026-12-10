"""Siły drużyn z kursów: ten sam Poisson atak/obrona, ale dopasowany do oczekiwanych goli RYNKU zamiast do goli.

Dla każdego rozegranego meczu z kursami (zamknięcia, inaczej „pre”; 1X2 i Over/Under 2,5 bez marży) liczymy
λ gospodarzy i gości, przy których rozkład Poissona daje te same szanse co rynek (`lambdas`). Model dopasowany do tych
λ ocenia drużyny tak, jak widzi je rynek, i przewiduje mecze, które jeszcze nie mają kursu – w rozgrywkach z historią kursów
(ligi; puchary jej nie mają i zostają przy modelu goli, zob. `predict`).

Powód (test 10.12.2026, archiwum football-data.co.uk 2016/17–2025/26, 20 lig, 57 697 meczów, walk-forward co tydzień):
log-loss 1X2 model goli 1,0240 → siły z kursów 1,0079 (−0,0161, 95% −0,0176…−0,0145), trafność 48,5% → 49,9%;
lepiej w 20/20 ligach i 9/9 sezonach; dobrze skalibrowane. Średni kurs „pre” 1,0011, Pinnacle zamknięcia 0,9974 –
gdy mecz ma kurs, rynek dalej wygrywa (waga sił w mieszance z rynkiem = 0), więc siły zastępują tylko brak rynku.
Mieszanie z modelem goli nic nie dodaje (waga 0). Ustawienia z tego testu: połowiczny zanik 30 dni, prior 0,2,
bez ściągania sumy goli (λ rynku są już „ściągnięte”).
"""
import math
from datetime import timedelta
from .model import PoissonModel, _devig, _dt

HALF_LIFE = 30          # dni – rynek szybko reaguje na formę i składy, stare kursy mało mówią
PRIOR = 0.2             # λ rynku mają mały szum, więc słabe ściąganie do średniej
WINDOW_DAYS = 400       # starsze mecze mają wagę < 0,0001 – pomijamy dla szybkości
MIN_TEAM = 5            # obie drużyny muszą mieć tyle meczów z kursami
MIN_COMP = 60           # rozgrywki muszą mieć tyle meczów z kursami (puchary ich nie mają → zostaje model goli)
_N = 10


def _pmf(lam):
    p = [math.exp(-lam)]
    for k in range(1, _N + 1):
        p.append(p[-1] * lam / k)
    return p


def _p_over25(t):
    return 1 - math.exp(-t) * (1 + t + t * t / 2)


def _home_share(lh, la):
    """p(gospodarz) / (p(gospodarz) + p(gość)) dla Poissona (λ_dom, λ_gość)."""
    ph, pa = _pmf(lh), _pmf(la)
    cum, below = 0.0, []
    for v in ph:              # below[j] = P(gole gospodarzy ≤ j)
        cum += v
        below.append(cum)
    p_home = sum(pa[j] * (1 - below[j]) for j in range(_N + 1))
    cum, p_away = 0.0, 0.0
    for i in range(_N + 1):   # P(gole gości > i) · P(gospodarze = i)
        cum += pa[i]
        p_away += ph[i] * (1 - cum)
    return p_home / (p_home + p_away)


def _bisect(f, target, lo, hi, it=40):
    """f rosnąca na [lo, hi] → x, dla którego f(x) ≈ target."""
    for _ in range(it):
        mid = (lo + hi) / 2
        if f(mid) < target:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2


def lambdas(p1x2, p_over=None, total=2.7):
    """Szanse rynku [1, X, 2] (+ opcjonalnie p(Over 2,5)) → (λ_dom, λ_gość).
    Suma goli T z Over 2,5 (suma dwóch Poissonów to Poisson(T)); bez O/U – `total` (średnia rozgrywek).
    Podział T między drużyny – tak, by p(1) / (p(1) + p(2)) zgadzało się z rynkiem."""
    if p_over and 0.02 < p_over < 0.98:
        total = _bisect(_p_over25, p_over, 0.2, 8.0)
    target = p1x2[0] / (p1x2[0] + p1x2[2])
    s = _bisect(lambda x: _home_share(total * x, total * (1 - x)), target, 0.01, 0.99, 30)
    return total * s, total * (1 - s)


def _league_totals(played, now):
    """Średnia goli w meczu dla rozgrywek (ostatni rok) – zastępuje O/U, gdy kursów O/U brak (Ekstraklasa, PropLine)."""
    acc = {}
    for m in played:
        if (now - _dt(m["date"])).days <= 365:
            a = acc.setdefault(m["comp"], [0, 0])
            a[0] += m["hg"] + m["ag"]
            a[1] += 1
    all_n = sum(n for _, n in acc.values())
    mean = sum(g for g, _ in acc.values()) / all_n if all_n else 2.7
    return {c: (g + 20 * mean) / (n + 20) for c, (g, n) in acc.items()}, mean


def market_rows(played, now, pl_fair=None):
    """Rozegrane mecze → wiersze {home, away, comp, date, hg=λ_dom, ag=λ_gość} z kursów rynku.
    pl_fair: {id meczu: [p1, pX, p2]} – Pinnacle bez marży z PropLine (np. puchary), gdy brak kursów z plików."""
    pl_fair = pl_fair or {}
    totals, mean = _league_totals(played, now)
    out = []
    since = now - timedelta(days=WINDOW_DAYS)
    for m in played:
        if _dt(m["date"]) < since:
            continue
        p = _devig(m.get("odds") or []) or _devig(m.get("odds_pre") or []) or pl_fair.get(m["id"])
        if not p:
            continue
        ou = _devig(m.get("ou_closing") or []) or _devig(m.get("ou_pre") or [])
        lh, la = lambdas(p, ou[0] if ou else None, totals.get(m["comp"], mean))
        out.append(dict(home=m["home"], away=m["away"], comp=m["comp"], date=m["date"], hg=lh, ag=la))
    return out


class MarketRatings:
    def __init__(self):
        self.model, self.n_comp = None, {}

    def __str__(self):
        return "mecze z kursami: " + (", ".join(f"{c} {n}" for c, n in sorted(self.n_comp.items())) or "brak")

    def fit(self, played, now, pl_fair=None):
        rows = market_rows(played, now, pl_fair)
        self.n_comp = {}
        for r in rows:
            self.n_comp[r["comp"]] = self.n_comp.get(r["comp"], 0) + 1
        if rows:
            self.model = PoissonModel(half_life=HALF_LIFE, prior=PRIOR, goals_shrink=1.0).fit(rows, now, iterations=40)
        return self

    def predict(self, home, away, comp):
        """[p1, pX, p2] albo None, gdy za mało kursów dla rozgrywek lub drużyn."""
        mod = self.model
        if mod is None or self.n_comp.get(comp, 0) < MIN_COMP:
            return None
        if min(mod.n_matches.get(home, 0), mod.n_matches.get(away, 0)) < MIN_TEAM:
            return None
        p = mod.predict(home, away, comp)
        return [p["p_home"], p["p_draw"], p["p_away"]]


def pl_fair_finished(con):
    """{id meczu: Pinnacle bez marży} dla rozegranych meczów z ostatnim odczytem PropLine."""
    out = {}
    for r in con.execute("""SELECT p.match_id, p.fair_h, p.fair_d, p.fair_a FROM pl_odds p
                            JOIN matches m ON m.id = p.match_id
                            WHERE m.status = 'FINISHED' AND p.fair_h > 0 AND p.fair_d > 0 AND p.fair_a > 0"""):
        s = r["fair_h"] + r["fair_d"] + r["fair_a"]
        out[r["match_id"]] = [r["fair_h"] / s, r["fair_d"] / s, r["fair_a"] / s]
    return out
