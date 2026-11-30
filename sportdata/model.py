"""Model predykcyjny: dwuwymiarowy Poisson (Maher / Dixon-Coles bez korekty niskich wyników).

Oczekiwane gole:  λ_dom = μ · H · atak_dom · obrona_gość,   λ_gość = μ · atak_gość · obrona_dom
- dopasowanie metodą największej wiarygodności (iteracyjne aktualizacje w formie zamkniętej),
- starsze mecze mają mniejszą wagę (połowiczny zanik co MODEL_HALF_LIFE_DAYS dni),
- "wirtualne" przeciętne mecze ściągają drużyny z małą liczbą danych do średniej.
Bez zewnętrznych bibliotek – działa w GitHub Actions w kilka sekund."""
import math
from datetime import datetime, timedelta
from .config import MODEL_HALF_LIFE_DAYS, MODEL_PRIOR_MATCHES, MODEL_MAX_GOALS


def _dt(s):
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


class PoissonModel:
    def __init__(self, half_life=MODEL_HALF_LIFE_DAYS, prior=MODEL_PRIOR_MATCHES):
        self.half_life, self.prior = half_life, prior
        self.att, self.dfn, self.mu, self.home_adv, self.n_matches = {}, {}, 1.3, 1.25, {}

    def fit(self, matches, ref_date, iterations=80):
        """matches: iterowalne dicty {home, away, hg, ag, date} (tylko rozegrane, przed ref_date)."""
        data = []
        for m in matches:
            age = (ref_date - _dt(m["date"])).total_seconds() / 86400
            if age < 0:
                continue
            data.append((m["home"], m["away"], m["hg"], m["ag"], 0.5 ** (age / self.half_life)))
        if not data:
            return self
        teams = {t for d in data for t in d[:2]}
        att = {t: 1.0 for t in teams}
        dfn = {t: 1.0 for t in teams}
        self.n_matches = {t: 0 for t in teams}
        for h, a, *_ in data:
            self.n_matches[h] += 1
            self.n_matches[a] += 1
        wsum = sum(d[4] for d in data)
        mu = sum(w * (hg + ag) for *_, hg, ag, w in data) / (2 * wsum)
        H, k = 1.25, self.prior * mu
        for _ in range(iterations):
            num_a = dict.fromkeys(teams, 0.0); den_a = dict.fromkeys(teams, 0.0)
            for h, a, hg, ag, w in data:
                num_a[h] += w * hg; den_a[h] += w * mu * H * dfn[a]
                num_a[a] += w * ag; den_a[a] += w * mu * dfn[h]
            att = {t: (num_a[t] + k) / (den_a[t] + k) for t in teams}
            num_d = dict.fromkeys(teams, 0.0); den_d = dict.fromkeys(teams, 0.0)
            for h, a, hg, ag, w in data:
                num_d[a] += w * hg; den_d[a] += w * mu * H * att[h]
                num_d[h] += w * ag; den_d[h] += w * mu * att[a]
            dfn = {t: (num_d[t] + k) / (den_d[t] + k) for t in teams}
            # normalizacja: średnia geometryczna = 1 (skala przechodzi do μ)
            ga = math.exp(sum(math.log(v) for v in att.values()) / len(att))
            gd = math.exp(sum(math.log(v) for v in dfn.values()) / len(dfn))
            att = {t: v / ga for t, v in att.items()}
            dfn = {t: v / gd for t, v in dfn.items()}
            H = (sum(w * hg for _, _, hg, _, w in data) /
                 sum(w * mu * att[h] * dfn[a] for h, a, _, _, w in data))
            mu = (sum(w * (hg + ag) for _, _, hg, ag, w in data) /
                  sum(w * (H * att[h] * dfn[a] + att[a] * dfn[h]) for h, a, _, _, w in data))
        self.att, self.dfn, self.mu, self.home_adv = att, dfn, mu, H
        return self

    def expected_goals(self, home, away):
        a = lambda t: self.att.get(t, 1.0)
        d = lambda t: self.dfn.get(t, 1.0)
        return self.mu * self.home_adv * a(home) * d(away), self.mu * a(away) * d(home)

    def predict(self, home, away):
        lh, la = self.expected_goals(home, away)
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

    def ratings(self):
        """Siła drużyny vs przeciętny rywal na neutralnym boisku (oczekiwane gole)."""
        base = self.mu * math.sqrt(self.home_adv)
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


def backtest(matches, end_date, weeks=12):
    """Uczciwy test kroczący: model uczony tylko na meczach sprzed danego tygodnia."""
    matches = sorted(matches, key=lambda m: m["date"])
    stats = {"model": [0, 0, 0], "baseline": [0, 0, 0], "n": 0}  # ll, brier, trafienia
    for w in range(weeks, 0, -1):
        start = end_date - timedelta(days=7 * w)
        stop = start + timedelta(days=7)
        train = [m for m in matches if _dt(m["date"]) < start]
        test = [m for m in matches if start <= _dt(m["date"]) < stop]
        if len(train) < 200 or not test:
            continue
        model = PoissonModel().fit(train, start, iterations=40)
        freq = [0, 0, 0]
        for m in train[-1500:]:
            freq[outcome(m["hg"], m["ag"])] += 1
        base = [f / sum(freq) for f in freq]
        for m in test:
            r = outcome(m["hg"], m["ag"])
            p = model.predict(m["home"], m["away"])
            probs = [p["p_home"], p["p_draw"], p["p_away"]]
            for key, pr in (("model", probs), ("baseline", base)):
                ll, br = score_probs(pr, r)
                stats[key][0] += ll; stats[key][1] += br
                stats[key][2] += int(max(range(3), key=lambda i: pr[i]) == r)
            stats["n"] += 1
    n = stats["n"] or 1
    fmt = lambda s: {"log_loss": s[0] / n, "brier": s[1] / n, "accuracy": s[2] / n}
    return {"n": stats["n"], "weeks": weeks, "model": fmt(stats["model"]), "baseline": fmt(stats["baseline"])}
