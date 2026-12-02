"""Rynki statystyczne: rzuty rożne, żółte kartki, faule i strzały. Prognozy TYLKO INFORMACYJNE: bez value i bez kuponu.

Dlaczego bez value: nie mamy żadnych kursów na te rynki (pliki football-data.co.uk ich nie mają), więc nie da się
sprawdzić, czy prognoza bije bukmachera. Do tego podatek 12% wymaga przewagi ≥ 13,6%, a model rożnych różni się od
zwykłej średniej ligi o tyle tylko w 2–3% meczów (test na archiwum, niżej).

Dane: kolumny HC/AC, HY/AY, HF/AF, HS/AS z plików football-data.co.uk (mmz4281), zapisywane razem z kursami
(`odds.save` → `save`) do tabeli `match_stats`, z tym samym kluczem co `odds` (rozgrywki, gospodarz, gość, dzień).
Ekstraklasa (new/POL.csv) i puchary tych kolumn nie mają, więc tam prognoz nie ma.

Model (dla każdej statystyki osobno, jak model goli): średnia ligi u siebie / na wyjeździe × „atak” drużyny (ile
ma rożnych względem średniej) × „obrona” rywala (ile pozwala), średnie ważone wiekiem meczu (`HALF_LIFE` dni),
z priorem `PRIOR` wirtualnych przeciętnych meczów. Potem odchylenie od średniej ligi jest ściągane współczynnikiem
`alpha` – bez tego model był zbyt pewny (rożne: mówił 73%, wypadało 63%). Rozkład sumy: ujemny dwumian z dyspersją `r`.

Parametry dopasowane na archiwum football-data.co.uk (20 lig, sezony 2019/20–2022/23) i sprawdzone na 2023/24–2025/26
(20 755 meczów, korekta Bonferroniego na 8 testów). Log-loss linii Over vs średnia ligi (2.12.2026):
rożne O9,5 0,6891 → 0,6858; kartki O4,5 0,6533 → 0,6464; faule O23,5 0,6474 → 0,6200; strzały O24,5 0,6577 → 0,6375.
Wszystkie poprawy istotne, ale małe (dla porównania model goli bije stałe częstości o 0,078 i nadal przegrywa z kursami).
Sędzia (tylko ligi angielskie i szkockie, i dopiero po meczu) poprawiał kartki do 0,6346 – w pliku przed meczem go nie ma."""
import math
from datetime import date, timedelta
from . import stats

MARKETS = {
    "rozne": {"name": "Rożne", "icon": "🚩", "cols": ("hc", "ac"), "alpha": 0.30, "r": 72.0},
    "kartki": {"name": "Żółte kartki", "icon": "🟨", "cols": ("hy", "ay"), "alpha": 0.48, "r": 537.0},
    "faule": {"name": "Faule", "icon": "🦵", "cols": ("hf", "af"), "alpha": 0.85, "r": 164.0},
    "strzaly": {"name": "Strzały", "icon": "🎯", "cols": ("hs", "as_"), "alpha": 0.72, "r": 94.5},
}
CSV_COLS = {"hc": "HC", "ac": "AC", "hy": "HY", "ay": "AY", "hr": "HR", "ar": "AR",
            "hf": "HF", "af": "AF", "hs": "HS", "as_": "AS"}
HALF_LIFE = 180.0   # dni: waga meczu spada o połowę
PRIOR = 6.0         # wirtualne przeciętne mecze drużyny
FLOOR = 0.3         # dolna granica średniej ligi (pierwsze mecze sezonu)
BT_WEEKS = 26       # backtest: ostatnie tygodnie
MIN_TEAM = 5        # backtest i prognoza: drużyna musi mieć tyle meczów ze statystykami


def _int(v):
    try:
        return int(float(v))
    except (TypeError, ValueError):
        return None


def save(con, comp, utc, home_id, away_id, row):
    """Statystyki rozegranego meczu z wiersza CSV (gdy plik je ma); zwraca True, gdy zapisano."""
    vals = {k: _int(row.get(c)) for k, c in CSV_COLS.items()}
    if any(vals[c] is None for m in MARKETS.values() for c in m["cols"]):
        return False
    con.execute(f"""INSERT OR REPLACE INTO match_stats (competition, home_id, away_id, day, {", ".join(CSV_COLS)}, referee)
                    VALUES (?,?,?,?,{",".join("?" * len(CSV_COLS))},?)""",
                (comp, home_id, away_id, utc[:10], *vals.values(), (row.get("Referee") or "").strip() or None))
    return True


def nb_pmf(k, m, r):
    p = r / (r + m)
    return math.exp(math.lgamma(k + r) - math.lgamma(r) - math.lgamma(k + 1) + r * math.log(p) + k * math.log(1 - p))


def p_over(line, m, r):
    return max(1e-6, min(1 - 1e-6, 1 - sum(nb_pmf(k, m, r) for k in range(int(math.floor(line)) + 1))))


def line_for(base):
    """Linia Over/Under dla ligi: średnia ligi zaokrąglona w dół + 0,5 (np. 9,8 rożnego → 9,5)."""
    return math.floor(base) + 0.5


class _EW:
    """Średnia ważona wiekiem z priorem: (Σ w·x + prior·k) / (Σ w + k)."""
    __slots__ = ("s", "w", "n", "day")

    def __init__(self):
        self.s = self.w = 0.0
        self.n = 0
        self.day = None

    def _decay(self, d):
        return 0.5 ** ((d - self.day).days / HALF_LIFE) if self.day else 1.0

    def get(self, d, prior, k):
        f = self._decay(d)
        return (self.s * f + prior * k) / (self.w * f + k) if self.w * f + k > 0 else prior

    def add(self, d, x):
        f = self._decay(d)
        self.s, self.w, self.n, self.day = self.s * f + x, self.w * f + 1, self.n + 1, d


class StatModel:
    """Jeden przebieg chronologiczny po wszystkich meczach ze statystykami. Każdy mecz jest najpierw
    prognozowany (tylko z wcześniejszych danych – to daje uczciwy backtest), a dopiero potem dopisywany."""

    def __init__(self):
        self.st = {k: {"lh": {}, "la": {}, "att": {}, "dfn": {}} for k in MARKETS}
        self.last = None

    def _get(self, table, key):
        return table.setdefault(key, _EW())

    def expect(self, key, comp, home, away, d):
        """(oczekiwana suma wg modelu, średnia ligi) albo None, gdy liga nie ma jeszcze danych."""
        s = self.st[key]
        if comp not in s["lh"]:
            return None
        mh = max(s["lh"][comp].get(d, 0, 0), FLOOR)
        ma = max(s["la"][comp].get(d, 0, 0), FLOOR)
        a = lambda t: self._get(s["att"], (comp, t)).get(d, 1.0, PRIOR)
        f = lambda t: self._get(s["dfn"], (comp, t)).get(d, 1.0, PRIOR)
        base = mh + ma
        raw = mh * a(home) * f(away) + ma * a(away) * f(home)
        return base + MARKETS[key]["alpha"] * (raw - base), base

    def n_matches(self, comp, team):
        e = self.st["rozne"]["att"].get((comp, team))
        return e.n if e else 0

    def add(self, row):
        d = date.fromisoformat(row["day"])
        comp, h, a = row["competition"], row["home_id"], row["away_id"]
        for key, m in MARKETS.items():
            s = self.st[key]
            xh, xa = row[m["cols"][0]], row[m["cols"][1]]
            if comp in s["lh"]:
                mh = max(s["lh"][comp].get(d, 0, 0), FLOOR)
                ma = max(s["la"][comp].get(d, 0, 0), FLOOR)
                self._get(s["att"], (comp, h)).add(d, xh / mh)
                self._get(s["dfn"], (comp, h)).add(d, xa / ma)
                self._get(s["att"], (comp, a)).add(d, xa / ma)
                self._get(s["dfn"], (comp, a)).add(d, xh / mh)
            self._get(s["lh"], comp).add(d, xh)
            self._get(s["la"], comp).add(d, xa)
        self.last = d

    def predict(self, comp, home, away, d):
        """{rynek: {"exp", "base", "line", "p_over"}} albo None (brak danych ligi lub za mało meczów drużyny)."""
        if min(self.n_matches(comp, home), self.n_matches(comp, away)) < MIN_TEAM:
            return None
        out = {}
        for key, m in MARKETS.items():
            e = self.expect(key, comp, home, away, d)
            if not e:
                return None
            exp, base = e
            line = line_for(base)
            out[key] = {"exp": round(exp, 2), "base": round(base, 2), "line": line,
                        "p_over": round(p_over(line, exp, m["r"]), 4)}
        return out


def run(con, now):
    """Model na wszystkich meczach ze statystykami + backtest ostatnich `BT_WEEKS` tygodni (prognoza każdego meczu
    tylko z wcześniejszych danych). Zwraca (model, backtest)."""
    rows = [dict(r) for r in con.execute("SELECT * FROM match_stats ORDER BY day, competition")]
    model = StatModel()
    start = (now - timedelta(weeks=BT_WEEKS)).date()
    pairs = {k: [] for k in MARKETS}
    for r in rows:
        d = date.fromisoformat(r["day"])
        if d >= start and min(model.n_matches(r["competition"], r["home_id"]),
                              model.n_matches(r["competition"], r["away_id"])) >= MIN_TEAM:
            for key, m in MARKETS.items():
                e = model.expect(key, r["competition"], r["home_id"], r["away_id"], d)
                if e:
                    y = r[m["cols"][0]] + r[m["cols"][1]]
                    pairs[key].append((y, e[0], e[1]))
        model.add(r)
    return model, backtest(pairs)


def backtest(pairs):
    """Log-loss linii Over (linia = średnia ligi w dół + 0,5) i średni błąd: model vs średnia ligi.
    Przedziały z korektą Bonferroniego na liczbę rynków."""
    z = stats.z_bonferroni(len(MARKETS))
    out = {}
    for key, ps in pairs.items():
        if not ps:
            continue
        r = MARKETS[key]["r"]
        ll_m, ll_b, err_m, err_b, cal = [], [], [], [], {}
        for y, exp, base in ps:
            line = line_for(base)
            over = y > line
            pm, pb = p_over(line, exp, r), p_over(line, base, r)
            ll_m.append(-math.log(pm if over else 1 - pm))
            ll_b.append(-math.log(pb if over else 1 - pb))
            err_m.append(abs(y - exp)); err_b.append(abs(y - base))
            c = cal.setdefault(min(int(pm * 10), 9), [0, 0.0, 0])
            c[0] += 1; c[1] += pm; c[2] += over
        d = stats.mean_ci([a - b for a, b in zip(ll_m, ll_b)], z)
        n = len(ps)
        out[key] = {"n": n, "model": sum(ll_m) / n, "base": sum(ll_b) / n,
                    "lo": d["lo"], "hi": d["hi"], "mae_model": sum(err_m) / n, "mae_base": sum(err_b) / n,
                    "over": sum(1 for y, _, b in ps if y > line_for(b)) / n,
                    "calibration": [[b, c[0], c[1] / c[0], c[2] / c[0]] for b, c in sorted(cal.items()) if c[0] >= 20]}
    return {"markets": out, "weeks": BT_WEEKS, "z": z} if out else None


def predict_upcoming(con, model, now, match_ids):
    """Prognozy dla nadchodzących meczów (zapis przed meczem w `stat_predictions`, rozegranych nie ruszamy)."""
    stamp = now.isoformat(timespec="seconds")
    out = {}
    for m in con.execute(f"""SELECT id, competition, home_id, away_id, utc_date FROM matches
                             WHERE id IN ({",".join("?" * len(match_ids))})""", list(match_ids)):
        p = model.predict(m["competition"], m["home_id"], m["away_id"], date.fromisoformat(m["utc_date"][:10]))
        if not p:
            continue
        out[m["id"]] = p
        con.execute("""INSERT OR REPLACE INTO stat_predictions (match_id, created_at, rozne, kartki, faule, strzaly)
                       VALUES (?,?,?,?,?,?)""", (m["id"], stamp, *(p[k]["exp"] for k in MARKETS)))
    con.commit()
    return out


def by_match(con):
    """{id meczu: {"rozne": suma, …}} – statystyki rozegranych meczów (dopasowanie jak kursy: dzień ±2)."""
    table = {}
    for r in con.execute("SELECT * FROM match_stats"):
        table.setdefault((r["competition"], r["home_id"], r["away_id"]), []).append(dict(r))
    out = {}
    if not table:
        return out
    for m in con.execute("SELECT id, competition, home_id, away_id, utc_date FROM matches WHERE status='FINISHED'"):
        cands = table.get((m["competition"], m["home_id"], m["away_id"]))
        if not cands:
            continue
        d = date.fromisoformat(m["utc_date"][:10])
        best = min(cands, key=lambda o: abs((date.fromisoformat(o["day"]) - d).days))
        if abs((date.fromisoformat(best["day"]) - d).days) <= 2:
            out[m["id"]] = {k: best[c[0]] + best[c[1]] for k, c in ((k, v["cols"]) for k, v in MARKETS.items())}
    return out
