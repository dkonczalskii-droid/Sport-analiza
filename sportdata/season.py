"""Symulacja reszty sezonu (Monte Carlo): szanse drużyn na 1. miejsce, czołówkę i spadek.

Każdy nierozegrany mecz ligi losowany jest z rozkładu wyników modelu Poissona (te same oczekiwane gole co
w prognozach), SIMS razy. Do bieżącej tabeli dodawane są punkty i bramki z losowania, kolejność: punkty, bilans
bramek, gole strzelone (bez meczów bezpośrednich i baraży – to przybliżenie).

Terminarz: mecze z bazy bez wyniku, a gdy liga nie ma pełnego terminarza (Ekstraklasa z football-data.co.uk ma tylko
najbliższą kolejkę), brakujące pary dokładane są z zasady „każdy z każdym u siebie i na wyjeździe”.

Ograniczenie: siła drużyn jest traktowana jako znana, więc szanse są nieco zbyt pewne (prawdziwa niepewność
modelu jest większa). Pokazujemy je jako orientację, nie jako kurs do gry."""
import bisect
import math
import random

SIMS = 5000
SEED = 2026          # stały, żeby liczby nie skakały między aktualizacjami bez zmiany danych
MAX_GOALS = 10
# strefy w tabeli: ile miejsc liczy się jako czołówka (puchary / awans) i ile spada bezpośrednio (bez baraży)
TOP = {"ELC": 2, "D2": 2}            # zaplecza: 2 miejsca = bezpośredni awans
TOP_DEFAULT = 4
RELEGATION = {"BL1": 2, "FL1": 2, "DED": 2, "PPL": 2, "D2": 2}
RELEGATION_DEFAULT = 3


def _score_table(lh, la):
    """Skumulowany rozkład wyników (gole gospodarza, gole gościa) do losowania jedną liczbą losową."""
    ph = [math.exp(-lh) * lh ** i / math.factorial(i) for i in range(MAX_GOALS + 1)]
    pa = [math.exp(-la) * la ** j / math.factorial(j) for j in range(MAX_GOALS + 1)]
    scores, cum, s = [], [], 0.0
    for i, a in enumerate(ph):
        for j, b in enumerate(pa):
            s += a * b
            scores.append((i, j)); cum.append(s)
    return scores, [c / s for c in cum]


def remaining_fixtures(finished, pending, teams):
    """Nierozegrane mecze: z terminarza + brakujące pary (gospodarz, gość) z pełnego „każdy z każdym”."""
    seen = {(m["home_id"], m["away_id"]) for m in finished} | {(m["home_id"], m["away_id"]) for m in pending}
    out = [(m["home_id"], m["away_id"]) for m in pending]
    out += [(h, a) for h in teams for a in teams if h != a and (h, a) not in seen]
    return out


def simulate(model, comp, finished, pending, sims=SIMS, seed=SEED):
    """{"sims", "left", "top", "rel", "teams": [{team, pts (średnio), first, top, rel}]} albo None."""
    teams = sorted({m["home_id"] for m in finished + pending} | {m["away_id"] for m in finished + pending})
    if len(teams) < 4 or not finished:
        return None
    base = {t: [0, 0, 0] for t in teams}   # punkty, bilans, gole strzelone
    for m in finished:
        h, a, hg, ag = m["home_id"], m["away_id"], m["home_goals"], m["away_goals"]
        base[h][1] += hg - ag; base[a][1] += ag - hg; base[h][2] += hg; base[a][2] += ag
        if hg > ag: base[h][0] += 3
        elif hg < ag: base[a][0] += 3
        else: base[h][0] += 1; base[a][0] += 1
    fixtures = [(h, a, *_score_table(*model.expected_goals(h, a, comp)))
                for h, a in remaining_fixtures(finished, pending, teams)]
    n_top = TOP.get(comp, TOP_DEFAULT)
    n_rel = RELEGATION.get(comp, RELEGATION_DEFAULT)
    rng = random.Random(seed)
    first = dict.fromkeys(teams, 0); top = dict.fromkeys(teams, 0); rel = dict.fromkeys(teams, 0)
    pts_sum = dict.fromkeys(teams, 0)
    for _ in range(sims):
        tab = {t: list(v) for t, v in base.items()}
        for h, a, scores, cum in fixtures:
            hg, ag = scores[min(bisect.bisect_left(cum, rng.random()), len(scores) - 1)]
            th, ta = tab[h], tab[a]
            th[1] += hg - ag; ta[1] += ag - hg; th[2] += hg; ta[2] += ag
            if hg > ag: th[0] += 3
            elif hg < ag: ta[0] += 3
            else: th[0] += 1; ta[0] += 1
        order = sorted(teams, key=lambda t: (-tab[t][0], -tab[t][1], -tab[t][2], rng.random()))
        first[order[0]] += 1
        for t in order[:n_top]:
            top[t] += 1
        for t in order[len(order) - n_rel:]:
            rel[t] += 1
        for t in teams:
            pts_sum[t] += tab[t][0]
    rows = [{"team": t, "pts": round(pts_sum[t] / sims, 1), "first": first[t] / sims, "top": top[t] / sims,
             "rel": rel[t] / sims} for t in teams]
    rows.sort(key=lambda r: (-r["pts"], -r["first"]))
    return {"sims": sims, "left": len(fixtures), "top": n_top, "rel": n_rel, "teams": rows}
