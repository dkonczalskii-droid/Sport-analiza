"""Model predykcyjny: dwuwymiarowy Poisson (Maher / Dixon-Coles bez korekty niskich wyników).

Oczekiwane gole:  λ_dom = μ_L · H_L · atak_dom · obrona_gość,   λ_gość = μ_L · atak_gość · obrona_dom
- μ_L (średnia goli) i H_L (przewaga gospodarza) są osobne dla każdych rozgrywek L, ściągane do wartości
  wspólnej, gdy rozgrywek jest mało danych (np. początek sezonu, Liga Mistrzów),
- dopasowanie metodą największej wiarygodności (iteracyjne aktualizacje w formie zamkniętej),
- starsze mecze mają mniejszą wagę (połowiczny zanik co MODEL_HALF_LIFE_DAYS dni),
- "wirtualne" przeciętne mecze ściągają drużyny z małą liczbą danych do średniej.
Bez zewnętrznych bibliotek – działa w GitHub Actions w kilka sekund."""
import hashlib
import math
from datetime import datetime, timedelta
from pathlib import Path
from . import stats as stats_mod
from .config import (MODEL_HALF_LIFE_DAYS, MODEL_PRIOR_MATCHES, MODEL_MAX_GOALS, MODEL_LEAGUE_PRIOR,
                     MODEL_GOALS_SHRINK)

# Wersja modelu zapisywana przy każdej prognozie (predictions.model_version, prediction_log).
# Podbij MODEL_VERSION przy świadomej zmianie modelu i dopisz opis w MODEL_NOTES. Dodatkowo do wersji
# doklejany jest skrót kodu modelu i jego parametrów – zmiana bez podbicia też da nową wersję, więc
# prognozy z różnych wersji nigdy się nie pomieszają.
MODEL_VERSION = "2026.12.9"
MODEL_NOTES = {
    "2026.12.1": "Poisson atak/obrona, μ i H osobno dla lig, prognoza łączona z kursami (waga z backtestu)",
    "2026.12.2": "Marża zdejmowana z kursów metodą potęgową zamiast proporcjonalnej (mniej zawyżeni outsiderzy)",
    "2026.12.3": "Value liczone po podatku 12% (próg +2% po podatku zamiast +10% przed); przy meczu status „BRAK ZAKŁADU” z powodem",
    "2026.12.4": "Prognoza łączona z najświeższym kursem Pinnacle bez marży (PropLine, odczyt ≤ 36 h), gdy jest; inaczej średnia rynku „pre”",
    "2026.12.5": "Value i kupon liczone od najlepszego świeżego (≤ 36 h) kursu polskiego bukmachera z PropLine zamiast starej średniej „pre”; kupon tylko 1X2",
    "2026.12.6": "Typ X, gdy remis jest najwyżej 6 pp za faworytem (DRAW_GAP), i znacznik 🤝 „mecz remisowy” przy p(X) ≥ 30% (DRAW_FLAG); prawdopodobieństwa bez zmian",
    "2026.12.7": "Suma oczekiwanych goli ściągana do średniej rozgrywek (T → s·T^0,8, MODEL_GOALS_SHRINK): mniej zawyżonych goli w meczach z mocnym atakiem i słabą obroną; podział goli między drużyny bez zmian",
    "2026.12.8": "Rynek w prognozie łączonej: świeży Pinnacle, a gdy go brak – świeże kursy polskich bukmacherów bez marży (przed starą średnią „pre”); Championship w PropLine; częstsze odczyty kursów przed meczami",
    "2026.12.9": "Mecze bez kursu (np. dalsze kolejki, część Ekstraklasy) prognozowane z sił drużyn liczonych z kursów poprzednich meczów zamiast z goli (archiwum 57,7 tys. meczów: log-loss −0,016, trafność +1,4 pp); puchary bez zmian",
}


def version():
    """Np. „2026.12.1+3fa2c1d”: numer nadany ręcznie + skrót kodu (model.py, value.py, sily.py) i parametrów modelu."""
    h = hashlib.sha1()
    here = Path(__file__).resolve().parent
    for name in ("model.py", "value.py", "sily.py"):
        h.update((here / name).read_bytes())
    h.update(repr((MODEL_HALF_LIFE_DAYS, MODEL_PRIOR_MATCHES, MODEL_MAX_GOALS, MODEL_LEAGUE_PRIOR,
                   MODEL_GOALS_SHRINK)).encode())
    return f"{MODEL_VERSION}+{h.hexdigest()[:7]}"


def _dt(s):
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


class PoissonModel:
    def __init__(self, half_life=MODEL_HALF_LIFE_DAYS, prior=MODEL_PRIOR_MATCHES, league_prior=MODEL_LEAGUE_PRIOR,
                 goals_shrink=MODEL_GOALS_SHRINK):
        """league_prior: siła ściągania μ_L i H_L do wartości wspólnej (w oczekiwanych golach);
        None = jedna wspólna μ i H dla wszystkich rozgrywek (stary model).
        goals_shrink: wykładnik γ dla sumy oczekiwanych goli (T → s_L·T^γ, s_L dobrane tak, by średnio zgadzało się
        z golami rozgrywek); 1 = bez zmian. Zob. _fit_shrink."""
        self.half_life, self.prior, self.league_prior = half_life, prior, league_prior
        self.goals_shrink, self.shrink_scale = goals_shrink, {}
        self.att, self.dfn, self.mu, self.home_adv, self.n_matches = {}, {}, 1.3, 1.25, {}
        self.league = {}   # kod rozgrywek -> {"mu", "home_adv", "n"}

    def fit(self, matches, ref_date, iterations=80):
        """matches: iterowalne dicty {home, away, hg, ag, date, comp} (tylko rozegrane, przed ref_date)."""
        data = []
        for m in matches:
            age = (ref_date - _dt(m["date"])).total_seconds() / 86400
            if age < 0:
                continue
            comp = m.get("comp") if self.league_prior is not None else None
            data.append((m["home"], m["away"], m["hg"], m["ag"], 0.5 ** (age / self.half_life), comp))
        if not data:
            return self
        teams = {t for d in data for t in d[:2]}
        comps = {d[5] for d in data}
        att = {t: 1.0 for t in teams}
        dfn = {t: 1.0 for t in teams}
        self.n_matches = {t: 0 for t in teams}
        n_comp = dict.fromkeys(comps, 0)
        for h, a, *_, c in data:
            self.n_matches[h] += 1
            self.n_matches[a] += 1
            n_comp[c] += 1
        wsum = sum(d[4] for d in data)
        mu = sum(w * (hg + ag) for *_, hg, ag, w, _ in data) / (2 * wsum)
        H, k = 1.25, self.prior * mu
        mu_c, H_c = dict.fromkeys(comps, mu), dict.fromkeys(comps, H)
        kl = self.league_prior or 0.0
        for _ in range(iterations):
            num_a = dict.fromkeys(teams, 0.0); den_a = dict.fromkeys(teams, 0.0)
            for h, a, hg, ag, w, c in data:
                m_, H_ = mu_c[c], H_c[c]
                num_a[h] += w * hg; den_a[h] += w * m_ * H_ * dfn[a]
                num_a[a] += w * ag; den_a[a] += w * m_ * dfn[h]
            # prior: k wirtualnych goli "przeciętnej" drużyny (atak = 1); skala jak w mianowniku
            att = {t: (num_a[t] + k) / (den_a[t] + k) for t in teams}
            num_d = dict.fromkeys(teams, 0.0); den_d = dict.fromkeys(teams, 0.0)
            for h, a, hg, ag, w, c in data:
                m_, H_ = mu_c[c], H_c[c]
                num_d[a] += w * hg; den_d[a] += w * m_ * H_ * att[h]
                num_d[h] += w * ag; den_d[h] += w * m_ * att[a]
            dfn = {t: (num_d[t] + k) / (den_d[t] + k) for t in teams}
            # normalizacja: średnia geometryczna = 1 (skala przechodzi do μ)
            ga = math.exp(sum(math.log(v) for v in att.values()) / len(att))
            gd = math.exp(sum(math.log(v) for v in dfn.values()) / len(dfn))
            att = {t: v / ga for t, v in att.items()}
            dfn = {t: v / gd for t, v in dfn.items()}
            # wartości wspólne (dla wszystkich rozgrywek razem)
            H = (sum(w * hg for _, _, hg, _, w, c in data) /
                 sum(w * mu_c[c] * att[h] * dfn[a] for h, a, _, _, w, c in data))
            mu = (sum(w * (hg + ag) for _, _, hg, ag, w, _ in data) /
                  sum(w * (H * att[h] * dfn[a] + att[a] * dfn[h]) for h, a, _, _, w, _ in data))
            if self.league_prior is None:
                mu_c, H_c = {None: mu}, {None: H}
                continue
            # osobno dla każdych rozgrywek, ściągnięte do wartości wspólnej
            hn, hd, mn, md = (dict.fromkeys(comps, 0.0) for _ in range(4))
            for h, a, hg, ag, w, c in data:
                hn[c] += w * hg; hd[c] += w * mu_c[c] * att[h] * dfn[a]
            H_c = {c: (hn[c] + kl * H) / (hd[c] + kl) for c in comps}
            for h, a, hg, ag, w, c in data:
                mn[c] += w * (hg + ag); md[c] += w * (H_c[c] * att[h] * dfn[a] + att[a] * dfn[h])
            mu_c = {c: (mn[c] + kl * mu) / (md[c] + kl) for c in comps}
        self.att, self.dfn, self.mu, self.home_adv = att, dfn, mu, H
        self.league = {c: {"mu": mu_c[c], "home_adv": H_c[c], "n": n_comp[c]}
                       for c in comps if c is not None}
        self._fit_shrink(data)
        return self

    def _fit_shrink(self, data):
        """Skala s_L dla ściągania sumy goli: ważone gole rozgrywek / ważona suma T^γ (ściągnięte do wspólnej skali
        z siłą MODEL_LEAGUE_PRIOR). Powód (backtest 9.12.2026, 5468 meczów, walk-forward): model z samym Poissonem
        atak × obrona zawyża gole w meczach z najwyższą sumą (≥ 3,5: xG 3,89 vs 3,38 w ligach, 4,06 vs 3,61 w pucharach)
        i zaniża w najniższych (2,22 vs 2,57)."""
        self.shrink_scale = {}
        g = self.goals_shrink
        if g is None or g == 1.0:
            return
        num, den = {}, {}
        for h, a, hg, ag, w, c in data:
            t = sum(self._raw_goals(h, a, c))
            num[c] = num.get(c, 0.0) + w * (hg + ag)
            den[c] = den.get(c, 0.0) + w * t ** g
        s_all = sum(num.values()) / sum(den.values())
        kl = self.league_prior or 0.0
        self.shrink_scale = {c: (num[c] + kl * s_all) / (den[c] + kl) for c in num}
        self.shrink_scale["*"] = s_all

    def params(self, comp=None):
        """(μ, H) dla rozgrywek; nieznane rozgrywki → wartości wspólne."""
        lg = self.league.get(comp)
        return (lg["mu"], lg["home_adv"]) if lg else (self.mu, self.home_adv)

    def _raw_goals(self, home, away, comp=None):
        a = lambda t: self.att.get(t, 1.0)
        d = lambda t: self.dfn.get(t, 1.0)
        mu, H = self.params(comp)
        return mu * H * a(home) * d(away), mu * a(away) * d(home)

    def expected_goals(self, home, away, comp=None):
        lh, la = self._raw_goals(home, away, comp)
        g = self.goals_shrink
        if not self.shrink_scale or g is None or g == 1.0:
            return lh, la
        key = comp if self.league_prior is not None else None
        s = self.shrink_scale.get(key, self.shrink_scale["*"])
        t = lh + la
        k = s * t ** g / t   # ta sama proporcja goli gospodarzy i gości – zmienia się tylko suma
        return lh * k, la * k

    def predict(self, home, away, comp=None):
        lh, la = self.expected_goals(home, away, comp)
        n = MODEL_MAX_GOALS
        ph = [math.exp(-lh) * lh ** i / math.factorial(i) for i in range(n + 1)]
        pa = [math.exp(-la) * la ** j / math.factorial(j) for j in range(n + 1)]
        p_home = p_draw = p_away = p_over = p_btts = 0.0
        best, best_p = (0, 0), -1
        for i in range(n + 1):
            for j in range(n + 1):
                p = ph[i] * pa[j]
                if i > j: p_home += p
                elif i == j: p_draw += p
                else: p_away += p
                if i + j > 2: p_over += p
                if i and j: p_btts += p
                if p > best_p: best, best_p = (i, j), p
        s = p_home + p_draw + p_away
        return {"p_home": p_home / s, "p_draw": p_draw / s, "p_away": p_away / s,
                "exp_home": lh, "exp_away": la, "p_over25": p_over, "p_btts": p_btts,
                "top_score": f"{best[0]}:{best[1]}"}

    def ratings(self, comp=None):
        """Siła drużyny vs przeciętny rywal tych rozgrywek na neutralnym boisku (oczekiwane gole)."""
        mu, H = self.params(comp)
        base = mu * math.sqrt(H)
        return {t: {"xg_for": base * self.att[t], "xg_against": base * self.dfn[t],
                    "n": self.n_matches.get(t, 0)} for t in self.att}


# Typ 1X2 (od 2026.12.6). Remis prawie nigdy nie jest najbardziej prawdopodobnym wynikiem (maks. p(X) ok. 33–36%),
# więc „typ = najwyższa szansa” nie dawał ani jednego X. Backtest na archiwum football-data.co.uk 2019–26 (21 660 meczów,
# 10 lig, model walk-forward + Pinnacle, 5.12.2026): X typowany, gdy p(X) ≥ p(faworyta) − DRAW_GAP. Przy 6 pp typ X
# dostaje 3,1% meczów (ok. 6 na 200), X trafiony w 31,8%, trafność wszystkich typów 52,59% → 52,50% (−0,10 pp,
# 95%: ±0,25 w 2019–23 i ±0,28 w 2023–26, czyli szum); 4 pp: 1,0% meczów, −0,01 pp; 8 pp: 7,0%, −0,39 pp;
# p(X) ≥ 30% jako typ: −0,7 pp. Dlatego większy zbiór meczów „pod remis” jest tylko znacznikiem (DRAW_FLAG), nie typem:
# 10% meczów z najwyższym p(X) kończy się remisem w 31% (średnio 25%).
DRAW_GAP = 0.06
DRAW_FLAG = 0.30


def pick(probs, gap=DRAW_GAP):
    """Typ 1X2 (0 = 1, 1 = X, 2 = 2): najbardziej prawdopodobny wynik, a remis także wtedy, gdy traci do faworyta ≤ gap."""
    i = max(range(3), key=lambda k: probs[k])
    return 1 if probs[1] >= probs[i] - gap - 1e-12 else i


def draw_flag(probs, threshold=DRAW_FLAG):
    """🤝 „mecz remisowy”: remis wyraźnie bardziej prawdopodobny niż zwykle (nie musi być typem)."""
    return probs[1] >= threshold


def draws_report(rows):
    """rows: [(prognoza 1X2, wynik)] → typy X i znacznik 🤝 w backteście (porównanie z typem = najwyższa szansa)."""
    n = len(rows)
    if not n:
        return None
    argmax = sum(max(range(3), key=lambda k: p[k]) == r for p, r in rows)
    xs = [r for p, r in rows if pick(p) == 1]
    fl = [r for p, r in rows if draw_flag(p)]
    return {"n": n, "draws": sum(r == 1 for _, r in rows), "acc_argmax": argmax / n,
            "acc_pick": sum(pick(p) == r for p, r in rows) / n,
            "x_n": len(xs), "x_hits": sum(r == 1 for r in xs),
            "flag_n": len(fl), "flag_draws": sum(r == 1 for r in fl), "gap": DRAW_GAP, "flag": DRAW_FLAG}


def outcome(hg, ag):
    return 0 if hg > ag else (1 if hg == ag else 2)


def score_probs(probs, result):
    """Log-loss i Brier dla jednego meczu (probs = [p_home, p_draw, p_away])."""
    eps = 1e-12
    ll = -math.log(max(probs[result], eps))
    brier = sum((p - (1 if k == result else 0)) ** 2 for k, p in enumerate(probs))
    return ll, brier


TAX = 0.12          # polski podatek od gier: 12% od stawki, czyli wygrana = 0,88 × kurs
# Value = oczekiwany zysk PO PODATKU co najmniej VALUE_EDGE: prognoza × kurs × 0,88 − 1 ≥ 2%. Przed podatkiem to
# przewaga ok. +16% (VALUE_EDGE_GROSS). Do 2.12.2026 próg wynosił +10% przed podatkiem, czyli po podatku −3,2%:
# taki „value” przegrywał nawet przy idealnej prognozie.
VALUE_EDGE = 0.02
VALUE_EDGE_GROSS = (1 + VALUE_EDGE) / (1 - TAX) - 1
# Kurs odniesienia dla value: średni kurs rynku („avg”). Najlepszy kurs („Max”) to szczyt wielu, często zagranicznych
# bukmacherów – value od niego wygląda w backteście świetnie, ale tego kursu zwykle nie da się zagrać w Polsce.
VALUE_ODDS = "avg"
VALUE_EDGES = (0.02, 0.05, 0.10, 0.15, 0.20)   # progi sprawdzane w backteście
BLEND_GRID = [i / 20 for i in range(21)]       # waga modelu: 0 = same kursy, 1 = sam model


def blend(model_probs, market, w):
    """Prognoza łączona: średnia geometryczna modelu (waga w) i rynku bez marży (waga 1 − w).
    Bez kursów zostaje sam model."""
    if not market:
        return list(model_probs)
    v = [max(a, 1e-9) ** w * max(b, 1e-9) ** (1 - w) for a, b in zip(model_probs, market)]
    return [x / sum(v) for x in v]


def fit_blend(rows):
    """rows: [(prob. modelu, prob. rynku sprzed meczu, wynik)] -> waga modelu z najniższym log-loss."""
    if not rows:
        return 1.0
    return min(BLEND_GRID, key=lambda w: sum(-math.log(max(blend(p, m, w)[r], 1e-12)) for p, m, r in rows))


def value_bet(probs, odds, edge=VALUE_EDGE_GROSS, tax=0.0):
    """Najlepszy zakład wg modelu: (indeks 0/1/2, oczekiwany zysk) albo None, gdy nic nie przekracza progu.
    `tax` > 0 = zysk liczony po podatku od stawki (wygrana = (1 − tax) × kurs); backtest liczy bez podatku."""
    if not odds:
        return None
    ev = [p * o * (1 - tax) - 1 for p, o in zip(probs, odds)]
    i = max(range(3), key=lambda k: ev[k])
    return (i, ev[i]) if ev[i] >= edge else None


TRUST_GAP = 0.10     # model różni się od rynku o ≥ 10 pp przy którymś wyniku → nie ufaj samemu modelowi
FEW_MATCHES = 10     # drużyna z mniej niż 10 meczami w danych modelu → mało danych


# Jak zdejmować marżę bukmachera z kursów. „power” (od 1.12.2026): p_i = (1/kurs_i)^k, k dobrane tak, by suma = 1.
# Metoda proporcjonalna („mult”, wcześniej domyślna) dzieli marżę po równo i przez to zawyża szanse outsiderów
# (faworyt–outsider). Test 1.12.2026 na archiwum football-data.co.uk (43 tys. meczów 2019–2026, kursy Pinnacle i średnie):
# po kursie bez marży przy kursach 7–12 ROI „mult” −16%, „power” −10%; log-loss średniej rynku w teście 2023–26
# 0,99807 → 0,99751. Na bazie 2026/27 (1288 meczów): 0,97773 → 0,97704.
DEVIG = "power"


def _devig(odds):
    if not odds or any(not o or o <= 1 for o in odds):
        return None
    inv = [1 / o for o in odds]
    if DEVIG != "power" or sum(inv) <= 1:   # kursy bez marży (np. najlepsze z wielu bukmacherów) – zwykłe skalowanie
        return [v / sum(inv) for v in inv]
    lo, hi = 1.0, 2.0                        # suma(inv^k) maleje z k; przy k = 1 jest > 1
    while sum(v ** hi for v in inv) > 1:
        hi *= 2
    for _ in range(60):                      # bisekcja – dokładność ~1e-18, bez numpy
        k = (lo + hi) / 2
        lo, hi = (k, hi) if sum(v ** k for v in inv) > 1 else (lo, k)
    p = [v ** hi for v in inv]
    return [x / sum(p) for x in p]


# Rynek w prognozie łączonej: najświeższy odczyt Pinnacle z PropLine (pl_odds.fair_*, już bez marży), gdy nie jest
# starszy niż PINNACLE_MAX_AGE_H godzin; inaczej średnia rynku „pre” z football-data.co.uk (zbierana zwykle we wtorek
# i piątek). Powód (backtest 3.12.2026, 1288 meczów): kursy bliżej meczu są wyraźnie lepsze – zamknięcie 0,9728 vs
# „pre” 0,9770 log-loss (różnica −0,0042, 95%: −0,0082…−0,0003); Pinnacle to najostrzejszy bukmacher. Historii odczytów
# PropLine nie ma (trzymamy tylko ostatni), więc efekt sprawdzamy na żywo (predictions.mkt_src).
# Od 2026.12.8 (9.12.2026): gdy Pinnacle meczu nie wystawił, rynek = świeże (≤ 36 h) kursy polskich bukmacherów bez
# marży (pl_odds.plf_*, mkt_src „pl”), dopiero potem średnia „pre”. Archiwum 20 114 meczów (10 lig, 2019–26):
# liczy się świeżość, nie bukmacher – Bet365 na zamknięciu 0,9799 vs średnia „pre” 0,9821 (−0,0022, 95% −0,0033…−0,0010),
# Pinnacle „pre” vs średnia „pre” −0,0001 (szum), Pinnacle na zamknięciu vs Bet365 na zamknięciu −0,0011.
# Na żywo (1–8.12.2026, 70 meczów): kursy PL bez marży 1,0491 vs średnia „pre” 1,0540.
# Wiek Pinnacle liczony od chwili, gdy go odczytano (pl_odds.fair_at), nie od ostatniego odczytu kursów PL.
PINNACLE_MAX_AGE_H = 36


def market_for(pre_odds, pl=None, now=None, max_age_h=PINNACLE_MAX_AGE_H):
    """(prawdopodobieństwa rynku bez marży, źródło) do prognozy łączonej: „pinnacle”, „pl”, „avg” albo (None, None).
    pl = wpis z propline.latest() dla meczu."""
    pl = pl or {}
    for key, at, src in (("fair", pl.get("fair_at") or pl.get("updated_at"), "pinnacle"),
                         ("plfair", pl.get("updated_at"), "pl")):
        fair = pl.get(key)
        if fair and now is not None and at:
            age_h = (now - _dt(at)).total_seconds() / 3600
            if 0 <= age_h <= max_age_h and all(f > 0 for f in fair):
                s = sum(fair)
                return [f / s for f in fair], src
    mk = market_probs(pre_odds)
    return (mk, "avg") if mk else (None, None)


def market_probs2(odds):
    """Kursy [over, under] -> prawdopodobieństwa bez marży (metoda wg DEVIG)."""
    return _devig(odds)


def market_probs(odds):
    """Kursy [1, X, 2] -> prawdopodobieństwa bez marży bukmachera (metoda wg DEVIG)."""
    return _devig(odds)


def calibration(rows, step=0.1):
    """Kalibracja: [(prognoza, czy się sprawdziło)] -> przedziały co 10 pp ze średnią prognozą i częstością.
    Dobra prognoza: w przedziale „60–70%” zdarza się mniej więcej w 65% przypadków."""
    bins = {}
    for p, hit in rows:
        b = bins.setdefault(min(int(p / step), int(1 / step) - 1), [0, 0.0, 0])
        b[0] += 1; b[1] += p; b[2] += hit
    return [{"lo": round(k * step, 2), "n": n, "p": sp / n, "freq": h / n}
            for k, (n, sp, h) in sorted(bins.items()) if n >= 5]


CLV_WEEKS = 26   # CLV liczymy na dłuższym oknie niż resztę backtestu – obejmuje wszystkie mecze z kursami w bazie


def backtest(matches, end_date, weeks=12, league_prior="default", clv_weeks=CLV_WEEKS):
    """Uczciwy test kroczący: model uczony tylko na meczach sprzed danego tygodnia.
    Mecze z kursami zamknięcia (klucz "odds") porównujemy też z rynkiem: to najtrudniejszy punkt odniesienia.
    Tygodnie starsze niż `weeks` (do `clv_weeks`) służą tylko do CLV – pozostałe wyniki się od nich nie zmieniają."""
    matches = sorted(matches, key=lambda m: m["date"])
    acc = lambda: [0.0, 0.0, 0]   # log-loss, Brier, trafienia
    stats = {"model": acc(), "baseline": acc(), "n": 0}
    market = {"model": acc(), "market": acc(), "n": 0}
    pairs = []   # (model, rynek sprzed meczu, kurs do gry, rynek zamknięcia, wynik) – do łączenia i value
    clv_rows = []   # (data, liga, model, rynek pre bez marży, kursy pre do gry, kursy zamknięcia, wynik) – CLV
    ll_pairs = []   # (log-loss modelu, log-loss zamknięcia) na tych samych meczach – przedział ufności różnicy
    ou_pairs = []   # to samo dla Over/Under 2,5: [p_over, p_under], wynik 0 = over, 1 = under
    trust = {k: {"n": 0, "model": 0.0, "market": 0.0} for k in ("zgodne", "rozbiezne", "malo_danych")}
    per_league = {}
    calib = {"model": [], "market": []}   # (prognoza, czy się sprawdziło) dla każdego z wyników 1/X/2
    drift_rows = []   # (tydzień od końca, model, rynek pre, wynik) – czy model ostatnio się psuje (drift)
    kw = {} if league_prior == "default" else {"league_prior": league_prior}

    def add(s, pr, r):
        ll, br = score_probs(pr, r)
        s[0] += ll; s[1] += br; s[2] += int(pick(pr) == r)

    draw_rows = []   # (prognoza modelu, rynek pre bez marży albo None, wynik) – typy X liczone na prognozie łączonej
    for w in range(max(weeks, clv_weeks or 0), 0, -1):
        start = end_date - timedelta(days=7 * w)
        stop = start + timedelta(days=7)
        train = [m for m in matches if _dt(m["date"]) < start]
        test = [m for m in matches if start <= _dt(m["date"]) < stop]
        if w > weeks:   # tylko CLV: mecze z kursami przed meczem i zamknięcia
            test = [m for m in test if m.get("odds") and m.get("odds_pre")]
        if len(train) < 200 or not test:
            continue
        model = PoissonModel(**kw).fit(train, start, iterations=40)
        if w > weeks:
            for m in test:
                p = model.predict(m["home"], m["away"], m.get("comp"))
                clv_rows.append((m["date"], m.get("comp"), [p["p_home"], p["p_draw"], p["p_away"]],
                                 market_probs(m["odds_pre"]), m.get("odds_avg") or m["odds_pre"], m["odds"],
                                 outcome(m["hg"], m["ag"])))
            continue
        freq = [0, 0, 0]
        for m in train[-1500:]:
            freq[outcome(m["hg"], m["ag"])] += 1
        base = [f / sum(freq) for f in freq]
        for m in test:
            r = outcome(m["hg"], m["ag"])
            p = model.predict(m["home"], m["away"], m.get("comp"))
            probs = [p["p_home"], p["p_draw"], p["p_away"]]
            add(stats["model"], probs, r); add(stats["baseline"], base, r)
            calib["model"] += [(q, k == r) for k, q in enumerate(probs)]
            stats["n"] += 1
            lg = per_league.setdefault(m.get("comp"), {"model": acc(), "baseline": acc(), "n": 0})
            add(lg["model"], probs, r); add(lg["baseline"], base, r); lg["n"] += 1
            mp = market_probs(m.get("odds"))
            if mp:
                add(market["model"], probs, r); add(market["market"], mp, r); market["n"] += 1
                ll_pairs.append((score_probs(probs, r)[0], score_probs(mp, r)[0]))
                lg.setdefault("market", acc()); lg.setdefault("model_m", acc()); lg["n_m"] = lg.get("n_m", 0) + 1
                add(lg["market"], mp, r); add(lg["model_m"], probs, r)
            pre = market_probs(m.get("odds_pre"))
            draw_rows.append((probs, pre, r))
            if pre:
                calib["market"] += [(q, k == r) for k, q in enumerate(pre)]
                drift_rows.append((w, probs, pre, r))
                pairs.append((probs, pre, m.get("odds_best") or m["odds_pre"], mp, r,
                              m.get("odds_avg") or m["odds_pre"]))
                if m.get("odds"):
                    clv_rows.append((m["date"], m.get("comp"), probs, pre, m.get("odds_avg") or m["odds_pre"],
                                     m["odds"], r))
                # kiedy nie ufać samemu modelowi: duża różnica względem rynku albo mało meczów drużyny
                key = "rozbiezne" if max(abs(a - b) for a, b in zip(probs, pre)) >= TRUST_GAP else "zgodne"
                few = min(model.n_matches.get(m["home"], 0), model.n_matches.get(m["away"], 0)) < FEW_MATCHES
                for k in (key, "malo_danych") if few else (key,):
                    t = trust[k]
                    t["n"] += 1; t["model"] += score_probs(probs, r)[0]; t["market"] += score_probs(pre, r)[0]
            ou_pre = market_probs2(m.get("ou_pre"))
            if ou_pre:
                ou_r = 0 if m["hg"] + m["ag"] > 2 else 1
                ou_pairs.append(([p["p_over25"], 1 - p["p_over25"]], ou_pre, m.get("ou_best") or m["ou_pre"],
                                 market_probs2(m.get("ou_closing")), ou_r))

    def fmt(s, n):
        n = n or 1
        return {"log_loss": s[0] / n, "brier": s[1] / n, "accuracy": s[2] / n}

    from . import clv as clv_mod   # tutaj, bo clv importuje model
    acc_ci = stats_mod.wilson(stats["model"][2], stats["n"])
    out = {"n": stats["n"], "weeks": weeks, "accuracy_ci": acc_ci and [acc_ci["lo"], acc_ci["hi"]],
           "market_diff": _diff(ll_pairs),
           "clv": clv_mod.backtest_report(clv_rows) if clv_rows else None,
           "model": fmt(stats["model"], stats["n"]), "baseline": fmt(stats["baseline"], stats["n"]),
           "market": {"n": market["n"], "model": fmt(market["model"], market["n"]),
                      "market": fmt(market["market"], market["n"])} if market["n"] else None,
           "blend": _blend_report(pairs, fmt, add, acc) if pairs else None,
           "ou": _ou_report(ou_pairs) if ou_pairs else None,
           "calibration": {k: calibration(v) for k, v in calib.items() if v},
           "drift": drift(drift_rows),
           "trust": {k: {"n": t["n"], "model": t["model"] / t["n"], "market": t["market"] / t["n"]}
                     for k, t in trust.items() if t["n"]},
           "leagues": {}}
    bw = out["blend"]["w"] if out["blend"] else 1.0
    out["draws"] = draws_report([(blend(p, pre, bw) if pre else p, r) for p, pre, r in draw_rows])
    for c, lg in per_league.items():
        if c is None:
            continue
        row = {"n": lg["n"], "model": fmt(lg["model"], lg["n"]), "baseline": fmt(lg["baseline"], lg["n"])}
        if lg.get("n_m"):
            row["market_n"] = lg["n_m"]
            row["market"] = fmt(lg["market"], lg["n_m"])
            row["model_m"] = fmt(lg["model_m"], lg["n_m"])
        out["leagues"][c] = row
    return out


DRIFT_WEEKS = 4   # „ostatnio” = tyle ostatnich tygodni backtestu; porównanie z wcześniejszymi tygodniami


def drift(rows, recent_weeks=DRIFT_WEEKS):
    """Alarm, gdy model ostatnio wyraźnie się pogorszył. Dwa testy na ostatnich `recent_weeks` tygodniach:
    - „gorszy”: przewaga rynku (log-loss model − kursy pre) wzrosła względem wcześniejszych tygodni, a przedział 95%
      zmiany jest cały powyżej zera,
    - „zbyt_pewny” / „zbyt_ostrozny”: faworyt modelu wygrywał rzadziej / częściej, niż model dawał mu szans,
      poza przedziałem 95% (Wilson).
    Zwraca liczby do wyświetlenia i listę alarmów (pusta = wszystko w normie)."""
    recent = [x for x in rows if x[0] <= recent_weeks]
    early = [x for x in rows if x[0] > recent_weeks]
    if len(recent) < 30 or len(early) < 30:
        return None
    d = lambda xs: [score_probs(p, r)[0] - score_probs(q, r)[0] for _, p, q, r in xs]
    a, b = d(recent), d(early)
    ma, mb = sum(a) / len(a), sum(b) / len(b)
    var = lambda xs, m: sum((x - m) ** 2 for x in xs) / (len(xs) - 1)
    se = math.sqrt(var(a, ma) / len(a) + var(b, mb) / len(b))
    out = {"weeks": recent_weeks, "n": len(recent), "n_early": len(early), "diff": ma, "diff_early": mb,
           "delta": ma - mb, "lo": ma - mb - stats_mod.Z95 * se, "hi": ma - mb + stats_mod.Z95 * se, "alerts": []}
    if out["lo"] > 0:
        out["alerts"].append("gorszy")
    fav = [(max(p), max(range(3), key=lambda k: p[k]) == r) for _, p, _, r in recent]
    hits = sum(h for _, h in fav)
    ci = stats_mod.wilson(hits, len(fav))
    out.update(fav_p=sum(p for p, _ in fav) / len(fav), fav_hit=hits / len(fav), fav_ci=[ci["lo"], ci["hi"]])
    if out["fav_p"] > ci["hi"]:
        out["alerts"].append("zbyt_pewny")
    elif out["fav_p"] < ci["lo"]:
        out["alerts"].append("zbyt_ostrozny")
    return out


def _diff(ll_pairs):
    """Log-loss modelu − log-loss kursów zamknięcia (średnio na mecz) z przedziałem 95%."""
    d = stats_mod.paired_diff([a for a, _ in ll_pairs], [b for _, b in ll_pairs])
    return d and {"n": d["n"], "diff": d["mean"], "lo": d["lo"], "hi": d["hi"]}


def _blend_report(pairs, fmt, add, acc):
    """Waga łączenia modelu z rynkiem dobrana w backteście, jakość prognozy łączonej i value przy różnych progach.
    Value grane po najlepszym kursie (gdy jest), stawka 1 j."""
    w = fit_blend([(p, m, r) for p, m, _, _, r, _ in pairs])
    s = {"model": acc(), "market": acc(), "blend": acc(), "closing": acc()}
    for p, m, _, cl, r, _ in pairs:
        add(s["model"], p, r); add(s["market"], m, r); add(s["blend"], blend(p, m, w), r)
    cl_rows = [(blend(p, m, w), cl, r) for p, m, _, cl, r, _ in pairs if cl]
    s2 = {"blend": acc(), "closing": acc()}
    for b, cl, r in cl_rows:
        add(s2["blend"], b, r); add(s2["closing"], cl, r)
    def value_grid(col):   # col 2 = najlepszy kurs (Max), 5 = średni kurs rynku
        grid = []
        for edge in VALUE_EDGES:
            hits, profits = 0, []
            for row in pairs:
                p, m, r, odds = row[0], row[1], row[4], row[col]
                v = value_bet(blend(p, m, w), odds, edge)
                if v:
                    hits += v[0] == r
                    profits.append(odds[v[0]] - 1 if v[0] == r else -1)
            grid.append({"edge": edge, "hits": hits, **stats_mod.bets(profits)})
        return grid
    return {"w": w, "n": len(pairs), "model": fmt(s["model"], len(pairs)), "market": fmt(s["market"], len(pairs)),
            "blend": fmt(s["blend"], len(pairs)), "n_closing": len(cl_rows),
            "blend_vs_closing": {"blend": fmt(s2["blend"], len(cl_rows)), "closing": fmt(s2["closing"], len(cl_rows))},
            "value": value_grid(2), "value_avg": value_grid(5), "value_odds": VALUE_ODDS}


def _ou_report(rows):
    """Over/Under 2,5: model kontra rynek, waga łączenia i value po najlepszym kursie (stawka 1 j.)."""
    ll = lambda p, r: -math.log(max(p[r], 1e-12))
    n = len(rows)
    w = fit_blend([(p, m, r) for p, m, _, _, r in rows])
    out = {"n": n, "w": w,
           "model": sum(ll(p, r) for p, _, _, _, r in rows) / n,
           "market": sum(ll(m, r) for _, m, _, _, r in rows) / n,
           "blend": sum(ll(blend(p, m, w), r) for p, m, _, _, r in rows) / n}
    cl = [(p, c, r) for p, _, _, c, r in rows if c]
    if cl:
        out["n_closing"] = len(cl)
        out["model_vs_closing"] = sum(ll(p, r) for p, _, r in cl) / len(cl)
        out["closing"] = sum(ll(c, r) for _, c, r in cl) / len(cl)
    grid = []
    for edge in VALUE_EDGES:
        profits = []
        for p, m, odds, _, r in rows:
            b = blend(p, m, w)
            ev = [b[i] * odds[i] - 1 for i in range(2)]
            i = 0 if ev[0] >= ev[1] else 1
            if ev[i] >= edge:
                profits.append(odds[i] - 1 if i == r else -1)
        grid.append({"edge": edge, **stats_mod.bets(profits)})
    out["value"] = grid
    # sam model bez łączenia – czy model w ogóle coś widzi w O/U
    k, profit = 0, 0.0
    for p, m, odds, _, r in rows:
        ev = [p[i] * odds[i] - 1 for i in range(2)]
        i = 0 if ev[0] >= ev[1] else 1
        if ev[i] >= VALUE_EDGE_GROSS:
            k += 1
            profit += odds[i] - 1 if i == r else -1
    out["value_model_only"] = {"n": k, "profit": profit, "roi": profit / k if k else None}
    return out
