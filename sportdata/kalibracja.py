"""Codzienna kontrola kalibracji: czy nowa wersja modelu wypada gorzej od poprzedniej (na rozegranych meczach).

Każda prognoza ma zapisaną wersję modelu (`prediction_log`), a mecze są prognozowane z wyprzedzeniem do kilku dni,
więc w chwili wdrożenia nowej wersji wiele meczów ma już prognozę starej. To daje uczciwe porównanie A/B na tych
samych meczach:
- stara wersja: jej OSTATNIA prognoza przed meczem (zwykle z ostatniego przebiegu przed wdrożeniem),
- nowa wersja: jej PIERWSZA prognoza tego meczu (pierwszy przebieg po wdrożeniu, kilka godzin później),
czyli obie liczone na niemal tych samych danych i kursach – różnią się głównie kodem. Gdyby wziąć ostatnią prognozę
nowej wersji (tuż przed meczem, ze świeższymi kursami), nowa wersja wypadałaby lepiej „za darmo”.

Miary: log-loss i Brier 1X2 prognozy łączonej (to, co widać w aplikacji), sam model (m_*) i Over/Under 2,5 (sam
model). Alarm „gorsza”, gdy różnica log-loss nowa − poprzednia ma cały przedział ufności powyżej zera (korekta
Bonferroniego na 2 testy: 1X2 i O/U), przy co najmniej MIN_N wspólnych meczach. Do tego każda wersja kontra rynek:
kurs zamknięcia bez marży (średnia rynku z football-data.co.uk), na tych samych meczach."""
from datetime import datetime
from . import stats
from .model import score_probs, outcome, market_probs, market_probs2
from . import odds as odds_mod

MIN_N = 30          # tyle wspólnych rozegranych meczów potrzeba, żeby ocenić nową wersję
Z_ALARM = stats.z_bonferroni(2)   # dwa testy naraz (1X2 i O/U) → z ≈ 2,24


def _dt(s):
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def _ll2(p_over, over):
    """Log-loss Over/Under 2,5 dla jednego meczu."""
    p = p_over if over else 1 - p_over
    return score_probs([p, 1 - p, 0.0], 0)[0]


def _brier2(p_over, over):
    return 2 * (p_over - (1 if over else 0)) ** 2


def _versions(con):
    """Wersje w kolejności wdrożenia (pierwsza prognoza) z opisem z model_versions."""
    notes = {r["version"]: r["notes"] for r in con.execute("SELECT version, notes FROM model_versions")}
    return [(r["v"], r["first"], notes.get(r["v"])) for r in con.execute(
        """SELECT model_version v, MIN(created_at) first FROM prediction_log
           WHERE model_version IS NOT NULL GROUP BY model_version ORDER BY first""")]


def _played(con):
    """{id meczu: (wynik 1X2, czy Over 2,5, data meczu)} dla rozegranych meczów z prognozą w historii."""
    out = {}
    for r in con.execute("""SELECT id, utc_date, home_goals hg, away_goals ag FROM matches
                            WHERE status='FINISHED' AND home_goals IS NOT NULL AND away_goals IS NOT NULL
                            AND id IN (SELECT match_id FROM prediction_log)"""):
        out[r["id"]] = (outcome(r["hg"], r["ag"]), r["hg"] + r["ag"] > 2, _dt(r["utc_date"]))
    return out


def _preds(con, played):
    """{wersja: {mecz: (pierwsza, ostatnia)}} – prognozy sprzed startu meczu; każda = słownik z p, m, ou."""
    out = {}
    for r in con.execute("""SELECT match_id, created_at, model_version, p_home, p_draw, p_away,
                                   m_home, m_draw, m_away, p_over25
                            FROM prediction_log WHERE model_version IS NOT NULL ORDER BY created_at"""):
        g = played.get(r["match_id"])
        if not g or _dt(r["created_at"]) >= g[2] or r["p_home"] is None:
            continue
        p = {"p": [r["p_home"], r["p_draw"], r["p_away"]],
             "m": [r["m_home"], r["m_draw"], r["m_away"]] if r["m_home"] is not None else None,
             "ou": r["p_over25"]}
        v = out.setdefault(r["model_version"], {})
        first = v[r["match_id"]][0] if r["match_id"] in v else p
        v[r["match_id"]] = (first, p)
    return out


def _metrics(p, g):
    """Log-loss/Brier jednej prognozy: 1X2 łączona, sam model, O/U 2,5 (None, gdy brak)."""
    r, over = g[0], g[1]
    ll, br = score_probs(p["p"], r)
    out = {"ll": ll, "br": br, "hit": None}
    if p["m"]:
        out["ll_m"] = score_probs(p["m"], r)[0]
    if p["ou"] is not None:
        out["ll_ou"] = _ll2(p["ou"], over)
        out["br_ou"] = _brier2(p["ou"], over)
    return out


def _diff(a, b, z=stats.Z95):
    """Średnia różnica a − b na parach z przedziałem (None, gdy za mało)."""
    d = stats.mean_ci([x - y for x, y in zip(a, b)], z)
    if not d:
        return None
    return {"n": d["n"], "diff": d["mean"], "lo": d["lo"], "hi": d["hi"]}


def _compare(old, new, played):
    """Nowa wersja kontra poprzednia na wspólnych meczach: ostatnia prognoza starej vs pierwsza nowej."""
    common = sorted(set(old) & set(new))
    rows = [(_metrics(old[i][1], played[i]), _metrics(new[i][0], played[i])) for i in common]
    out = {"n": len(rows)}
    for key in ("ll", "br", "ll_m", "ll_ou", "br_ou"):
        pairs = [(b[key], a[key]) for a, b in rows if key in a and key in b]
        if not pairs:
            continue
        z = Z_ALARM if key in ("ll", "ll_ou") else stats.Z95
        out[key] = _diff([x for x, _ in pairs], [y for _, y in pairs], z)
        out[key]["old"] = sum(y for _, y in pairs) / len(pairs)
        out[key]["new"] = sum(x for x, _ in pairs) / len(pairs)
    return out


def _vs_market(preds, played, book):
    """Wersja kontra rynek: ostatnia prognoza przed meczem vs kurs zamknięcia bez marży (1X2 i O/U)."""
    one, ou = [], []
    for i, (_, last) in preds.items():
        o = book.get(i) or {}
        g = played[i]
        cl = market_probs(o.get("closing"))
        if cl:
            one.append((score_probs(last["p"], g[0])[0], score_probs(cl, g[0])[0]))
        clo = market_probs2(o.get("ou_closing"))
        if clo and last["ou"] is not None:
            ou.append((_ll2(last["ou"], g[1]), _ll2(clo[0], g[1])))
    out = {}
    for key, pairs in (("x12", one), ("ou", ou)):
        if pairs:
            d = _diff([a for a, _ in pairs], [b for _, b in pairs])
            d["model"] = sum(a for a, _ in pairs) / len(pairs)
            d["market"] = sum(b for _, b in pairs) / len(pairs)
            out[key] = d
    return out


def check(con, now=None):
    """Raport kontroli kalibracji (dane do aplikacji, ostrzeżeń i powiadomień):
    {"versions": [...], "pairs": [...], "current": porównanie najnowszej wersji, "alerts": [...], "status": ...}."""
    played = _played(con)
    if not played:
        return None
    preds = _preds(con, played)
    book = odds_mod.by_match(con)
    order = [v for v in _versions(con)]
    versions = []
    for v, first, notes in order:
        p = preds.get(v, {})
        row = {"version": v, "first": first, "notes": notes, "n": len(p)}
        if p:
            ms = [_metrics(last, played[i]) for i, (_, last) in p.items()]
            row["log_loss"] = sum(m["ll"] for m in ms) / len(ms)
            row["brier"] = sum(m["br"] for m in ms) / len(ms)
            ou = [m["ll_ou"] for m in ms if "ll_ou" in m]
            row["log_loss_ou"] = sum(ou) / len(ou) if ou else None
            row["market"] = _vs_market(p, played, book)
        versions.append(row)
    pairs = []
    for (a, _, _), (b, _, nb) in zip(order, order[1:]):
        c = _compare(preds.get(a, {}), preds.get(b, {}), played)
        pairs.append({"old": a, "new": b, "notes": nb, **c})
    current = pairs[-1] if pairs else None
    alerts = []
    status = "brak"   # brak poprzedniej wersji
    if current:
        if current["n"] < MIN_N:
            status = "zbiera"
        else:
            status = "ok"
            for key, name in (("ll", "1x2"), ("ll_ou", "ou")):
                d = current.get(key)
                if d and d["lo"] is not None and d["lo"] > 0:
                    alerts.append(name)
            if alerts:
                status = "gorsza"
            elif any((current.get(k) or {}).get("hi") is not None and current[k]["hi"] < 0 for k in ("ll", "ll_ou")):
                status = "lepsza"
    # ostatnie rozstrzygnięte porównanie, gdy najnowsza wersja dopiero zbiera mecze
    decided = next((p for p in reversed(pairs) if p["n"] >= MIN_N), None)
    return {"min_n": MIN_N, "z": Z_ALARM, "versions": versions, "pairs": pairs, "current": current,
            "decided": decided if decided is not current else None, "status": status, "alerts": alerts}


def warnings(k):
    """Teksty na żółty pasek w aplikacji (pusta lista = w normie)."""
    if not k or not k.get("alerts"):
        return []
    c = k["current"]
    out = []
    for name, key, label in (("1x2", "ll", "1X2"), ("ou", "ll_ou", "Over/Under 2,5")):
        if name in k["alerts"]:
            d = c[key]
            out.append(f"Nowa wersja modelu {c['new'].split('+')[0]} wypada gorzej od poprzedniej "
                       f"({c['old'].split('+')[0]}) w {label}: log-loss +{d['diff']:.3f} na mecz na {d['n']} wspólnych "
                       f"meczach (przedział {d['lo']:+.3f}…{d['hi']:+.3f}) – rozważ powrót do poprzedniej wersji")
    return out


def summary(k):
    """Jedna linia do logu przebiegu."""
    if not k:
        return "brak rozegranych meczów z prognozami"
    c = k["current"]
    if not c:
        return "jedna wersja modelu – nie ma z czym porównać"
    head = f"{c['new'].split('+')[0]} vs {c['old'].split('+')[0]}: {c['n']} wspólnych meczów"
    if k["status"] == "zbiera":
        return f"{head} (ocena od {MIN_N})"
    d = c.get("ll")
    return f"{head}, log-loss 1X2 {d['diff']:+.4f} ({d['lo']:+.4f}…{d['hi']:+.4f}) → {k['status']}"
