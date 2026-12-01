"""Model predykcyjny: dwuwymiarowy Poisson z korektą Dixona-Colesa dla niskich wyników (0:0, 1:0, 0:1, 1:1).

Oczekiwane gole:  λ_dom = μ_L · H_L · atak_dom · obrona_gość,   λ_gość = μ_L · atak_gość · obrona_dom
- μ_L (średnia goli) i H_L (przewaga gospodarza) są osobne dla każdych rozgrywek L, ściągane do wartości
  wspólnej, gdy rozgrywek jest mało danych (np. początek sezonu, Liga Mistrzów),
- dopasowanie metodą największej wiarygodności (iteracyjne aktualizacje w formie zamkniętej),
- starsze mecze mają mniejszą wagę (połowiczny zanik co MODEL_HALF_LIFE_DAYS dni),
- "wirtualne" przeciętne mecze ściągają drużyny z małą liczbą danych do średniej,
- korekta Dixona-Colesa: zwykły Poisson zakłada niezależne gole gospodarza i gościa, a w praktyce 0:0 i 1:1
  zdarzają się częściej (mecze „zamknięte”). Parametr ρ < 0 przesuwa prawdopodobieństwo z 1:0/0:1 na 0:0/1:1,
  czyli w stronę remisów; ρ dobieramy metodą największej wiarygodności po dopasowaniu sił drużyn.
Bez zewnętrznych bibliotek – działa w GitHub Actions w kilka sekund."""
import math
from datetime import datetime, timedelta
from .config import MODEL_HALF_LIFE_DAYS, MODEL_PRIOR_MATCHES, MODEL_MAX_GOALS, MODEL_LEAGUE_PRIOR

RHO_GRID = [i / 100 for i in range(-25, 16)]   # zakres ρ sprawdzany przy dopasowaniu (typowo -0,15…0)


def dc_tau(i, j, lh, la, rho):
    """Mnożnik Dixona-Colesa dla wyniku i:j (tylko wyniki do 1:1, reszta bez zmian)."""
    if i == 0 and j == 0:
        return 1 - lh * la * rho
    if i == 0 and j == 1:
        return 1 + lh * rho
    if i == 1 and j == 0:
        return 1 + la * rho
    if i == 1 and j == 1:
        return 1 - rho
    return 1.0


def _dt(s):
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


class PoissonModel:
    def __init__(self, half_life=MODEL_HALF_LIFE_DAYS, prior=MODEL_PRIOR_MATCHES, league_prior=MODEL_LEAGUE_PRIOR,
                 dixon_coles=True):
        """league_prior: siła ściągania μ_L i H_L do wartości wspólnej (w oczekiwanych golach);
        None = jedna wspólna μ i H dla wszystkich rozgrywek (stary model).
        dixon_coles: False = zwykły Poisson (ρ = 0)."""
        self.half_life, self.prior, self.league_prior = half_life, prior, league_prior
        self.dixon_coles, self.rho = dixon_coles, 0.0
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
        if self.dixon_coles:
            self.rho = self._fit_rho(data)
        return self

    def _fit_rho(self, data):
        """ρ z największą ważoną wiarygodnością przy ustalonych siłach drużyn. Liczą się tylko mecze do 1:1."""
        low = []
        for h, a, hg, ag, w, c in data:
            if hg <= 1 and ag <= 1:
                lh, la = self.expected_goals(h, a, c)
                low.append((hg, ag, lh, la, w))
        if not low:
            return 0.0

        def loglik(rho):
            total = 0.0
            for hg, ag, lh, la, w in low:
                t = dc_tau(hg, ag, lh, la, rho)
                if t <= 0:
                    return float("-inf")
                total += w * math.log(t)
            return total
        return max(RHO_GRID, key=loglik)

    def params(self, comp=None):
        """(μ, H) dla rozgrywek; nieznane rozgrywki → wartości wspólne."""
        lg = self.league.get(comp)
        return (lg["mu"], lg["home_adv"]) if lg else (self.mu, self.home_adv)

    def expected_goals(self, home, away, comp=None):
        a = lambda t: self.att.get(t, 1.0)
        d = lambda t: self.dfn.get(t, 1.0)
        mu, H = self.params(comp)
        return mu * H * a(home) * d(away), mu * a(away) * d(home)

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
                if i <= 1 and j <= 1 and self.rho:
                    p *= dc_tau(i, j, lh, la, self.rho)
                if i > j: p_home += p
                elif i == j: p_draw += p
                else: p_away += p
                if i + j > 2: p_over += p
                if i and j: p_btts += p
                if p > best_p: best, best_p = (i, j), p
        s = p_home + p_draw + p_away
        return {"p_home": p_home / s, "p_draw": p_draw / s, "p_away": p_away / s,
                "exp_home": lh, "exp_away": la, "p_over25": p_over / s, "p_btts": p_btts / s,
                "top_score": f"{best[0]}:{best[1]}"}

    def ratings(self, comp=None):
        """Siła drużyny vs przeciętny rywal tych rozgrywek na neutralnym boisku (oczekiwane gole)."""
        mu, H = self.params(comp)
        base = mu * math.sqrt(H)
        return {t: {"xg_for": base * self.att[t], "xg_against": base * self.dfn[t],
                    "n": self.n_matches.get(t, 0)} for t in self.att}


def outcome(hg, ag):
    return 0 if hg > ag else (1 if hg == ag else 2)


def score_probs(probs, result):
    """Log-loss i Brier dla jednego meczu (probs = [p_home, p_draw, p_away])."""
    eps = 1e-12
    ll = -math.log(max(probs[result], eps))
    brier = sum((p - (1 if k == result else 0)) ** 2 for k, p in enumerate(probs))
    return ll, brier


VALUE_EDGE = 0.10   # value = prognoza daje co najmniej 10% oczekiwanego zysku przy najlepszym kursie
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


def value_bet(probs, odds, edge=VALUE_EDGE):
    """Najlepszy zakład wg modelu: (indeks 0/1/2, oczekiwany zysk) albo None, gdy nic nie przekracza progu."""
    if not odds:
        return None
    ev = [p * o - 1 for p, o in zip(probs, odds)]
    i = max(range(3), key=lambda k: ev[k])
    return (i, ev[i]) if ev[i] >= edge else None


def market_probs(odds):
    """Kursy [1, X, 2] -> prawdopodobieństwa bez marży bukmachera (proporcjonalnie)."""
    if not odds or any(not o or o <= 1 for o in odds):
        return None
    inv = [1 / o for o in odds]
    return [v / sum(inv) for v in inv]


def backtest(matches, end_date, weeks=12, league_prior="default", dixon_coles=True):
    """Uczciwy test kroczący: model uczony tylko na meczach sprzed danego tygodnia.
    Mecze z kursami zamknięcia (klucz "odds") porównujemy też z rynkiem: to najtrudniejszy punkt odniesienia."""
    matches = sorted(matches, key=lambda m: m["date"])
    acc = lambda: [0.0, 0.0, 0]   # log-loss, Brier, trafienia
    stats = {"model": acc(), "baseline": acc(), "n": 0}
    market = {"model": acc(), "market": acc(), "n": 0}
    pairs = []   # (model, rynek sprzed meczu, kurs do gry, rynek zamknięcia, wynik) – do łączenia i value
    per_league = {}
    kw = {"dixon_coles": dixon_coles}
    if league_prior != "default":
        kw["league_prior"] = league_prior

    def add(s, pr, r):
        ll, br = score_probs(pr, r)
        s[0] += ll; s[1] += br; s[2] += int(max(range(3), key=lambda i: pr[i]) == r)

    for w in range(weeks, 0, -1):
        start = end_date - timedelta(days=7 * w)
        stop = start + timedelta(days=7)
        train = [m for m in matches if _dt(m["date"]) < start]
        test = [m for m in matches if start <= _dt(m["date"]) < stop]
        if len(train) < 200 or not test:
            continue
        model = PoissonModel(**kw).fit(train, start, iterations=40)
        freq = [0, 0, 0]
        for m in train[-1500:]:
            freq[outcome(m["hg"], m["ag"])] += 1
        base = [f / sum(freq) for f in freq]
        for m in test:
            r = outcome(m["hg"], m["ag"])
            p = model.predict(m["home"], m["away"], m.get("comp"))
            probs = [p["p_home"], p["p_draw"], p["p_away"]]
            add(stats["model"], probs, r); add(stats["baseline"], base, r)
            stats["n"] += 1
            lg = per_league.setdefault(m.get("comp"), {"model": acc(), "baseline": acc(), "n": 0})
            add(lg["model"], probs, r); add(lg["baseline"], base, r); lg["n"] += 1
            mp = market_probs(m.get("odds"))
            if mp:
                add(market["model"], probs, r); add(market["market"], mp, r); market["n"] += 1
                lg.setdefault("market", acc()); lg.setdefault("model_m", acc()); lg["n_m"] = lg.get("n_m", 0) + 1
                add(lg["market"], mp, r); add(lg["model_m"], probs, r)
            pre = market_probs(m.get("odds_pre"))
            if pre:
                pairs.append((probs, pre, m.get("odds_best") or m["odds_pre"], mp, r))

    def fmt(s, n):
        n = n or 1
        return {"log_loss": s[0] / n, "brier": s[1] / n, "accuracy": s[2] / n}

    out = {"n": stats["n"], "weeks": weeks,
           "model": fmt(stats["model"], stats["n"]), "baseline": fmt(stats["baseline"], stats["n"]),
           "market": {"n": market["n"], "model": fmt(market["model"], market["n"]),
                      "market": fmt(market["market"], market["n"])} if market["n"] else None,
           "blend": _blend_report(pairs, fmt, add, acc) if pairs else None,
           "leagues": {}}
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


def _blend_report(pairs, fmt, add, acc):
    """Waga łączenia modelu z rynkiem dobrana w backteście, jakość prognozy łączonej i value przy różnych progach.
    Value grane po najlepszym kursie (gdy jest), stawka 1 j."""
    w = fit_blend([(p, m, r) for p, m, _, _, r in pairs])
    s = {"model": acc(), "market": acc(), "blend": acc(), "closing": acc()}
    n_cl = 0
    for p, m, _, cl, r in pairs:
        add(s["model"], p, r); add(s["market"], m, r); add(s["blend"], blend(p, m, w), r)
    cl_rows = [(blend(p, m, w), cl, r) for p, m, _, cl, r in pairs if cl]
    s2 = {"blend": acc(), "closing": acc()}
    for b, cl, r in cl_rows:
        add(s2["blend"], b, r); add(s2["closing"], cl, r)
    grid = []
    for edge in VALUE_EDGES:
        n, profit = 0, 0.0
        for p, m, odds, _, r in pairs:
            v = value_bet(blend(p, m, w), odds, edge)
            if v:
                n += 1
                profit += odds[v[0]] - 1 if v[0] == r else -1
        grid.append({"edge": edge, "n": n, "profit": profit, "roi": profit / n if n else None})
    return {"w": w, "n": len(pairs), "model": fmt(s["model"], len(pairs)), "market": fmt(s["market"], len(pairs)),
            "blend": fmt(s["blend"], len(pairs)), "n_closing": len(cl_rows),
            "blend_vs_closing": {"blend": fmt(s2["blend"], len(cl_rows)), "closing": fmt(s2["closing"], len(cl_rows))},
            "value": grid}
