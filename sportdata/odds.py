"""Kursy bukmacherów 1X2 i Over/Under 2,5 z plików football-data.co.uk: zapis, dopasowanie do meczów, value.

- Przed meczem ("pre"): Pinnacle, a gdy go brak średnia rynku albo Bet365 – to są kursy, które da się zagrać.
  W sezonie 2026/27 pliki nie mają kolumn Pinnacle, więc w praktyce „pre” = średnia rynku (pre_src = "Avg").
- Zamknięcia ("closing"): ostatnie kursy przed startem; najtrudniejszy punkt odniesienia dla modelu.
Kursy trzymamy w osobnej tabeli z kluczem (rozgrywki, gospodarz, gość, dzień), a do meczu dopasowujemy je
z tolerancją ±2 dni – terminarz z innego źródła może mieć mecz o innej godzinie albo przesunięty o dzień."""
from datetime import date
from . import markets

PRE = [("PS", ("PSH", "PSD", "PSA")), ("Avg", ("AvgH", "AvgD", "AvgA")), ("B365", ("B365H", "B365D", "B365A")),
       ("Avg", ("BbAvH", "BbAvD", "BbAvA"))]
# najlepszy kurs spośród bukmacherów w pliku (zbierany razem z „pre”) – po nim realnie się gra value
BEST = [("Max", ("MaxH", "MaxD", "MaxA")), ("Max", ("BbMxH", "BbMxD", "BbMxA"))]
# średni kurs rynku – realniejszy punkt odniesienia dla value niż „Max” (szczyt wielu, często zagranicznych bukmacherów)
AVG = [("Avg", ("AvgH", "AvgD", "AvgA")), ("Avg", ("BbAvH", "BbAvD", "BbAvA"))]
CLOSING = [("PS", ("PSCH", "PSCD", "PSCA")), ("Avg", ("AvgCH", "AvgCD", "AvgCA")),
           ("B365", ("B365CH", "B365CD", "B365CA"))]

# Over/Under 2,5: [over, under]
OU_PRE = [("PS", ("P>2.5", "P<2.5")), ("Avg", ("Avg>2.5", "Avg<2.5")), ("B365", ("B365>2.5", "B365<2.5")),
          ("Avg", ("BbAv>2.5", "BbAv<2.5"))]
OU_BEST = [("Max", ("Max>2.5", "Max<2.5")), ("Max", ("BbMx>2.5", "BbMx<2.5"))]
OU_CLOSING = [("PS", ("PC>2.5", "PC<2.5")), ("Avg", ("AvgC>2.5", "AvgC<2.5")), ("B365", ("B365C>2.5", "B365C<2.5"))]
OU_COLS = ("ou_pre_o", "ou_pre_u", "ou_best_o", "ou_best_u", "ou_cl_o", "ou_cl_u")


def _num(v):
    try:
        x = float(v)
        return x if x > 1 else None
    except (TypeError, ValueError):
        return None


def _pick(row, options):
    for src, cols in options:
        vals = [_num(row.get(c)) for c in cols]
        if all(vals):
            return vals, src
    return None, None


def from_row(row, finished):
    """Wiersz CSV -> (pre, pre_src, closing, closing_src, best, avg). W plikach z terminarzem nowych lig kolumny
    „zamknięcia” (PSCH…) to po prostu bieżące kursy, więc dla meczu przyszłego traktujemy je jak „pre”."""
    pre, ps = _pick(row, PRE)
    cl, cs = _pick(row, CLOSING)
    if not finished and cl and not pre:
        pre, ps, cl, cs = cl, cs, None, None
        best, _ = _pick(row, [("Max", ("MaxCH", "MaxCD", "MaxCA"))])
        avg, _ = _pick(row, [("Avg", ("AvgCH", "AvgCD", "AvgCA"))])
    else:
        best, _ = _pick(row, BEST)
        avg, _ = _pick(row, AVG)
    return pre, ps, cl, cs, best, avg


def ou_from_row(row):
    """Wiersz CSV -> (pre, best, closing) dla Over/Under 2,5, każde [over, under] albo None."""
    return _pick(row, OU_PRE)[0], _pick(row, OU_BEST)[0], _pick(row, OU_CLOSING)[0]


def save(con, comp, utc, home_id, away_id, row, finished, now):
    if finished:   # rożne, kartki, faule, strzały z tego samego wiersza (markets.py) – niezależnie od kursów
        markets.save(con, comp, utc, home_id, away_id, row)
    pre, ps, cl, cs, best, avg = from_row(row, finished)
    ou = ou_from_row(row)
    if not pre and not cl and not any(ou):
        return False
    con.execute(
        """INSERT INTO odds (competition, home_id, away_id, day, pre_h, pre_d, pre_a, pre_src,
                             cl_h, cl_d, cl_a, cl_src, updated_at, best_h, best_d, best_a, avg_h, avg_d, avg_a)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
           ON CONFLICT(competition, home_id, away_id, day) DO UPDATE SET
             pre_h=COALESCE(excluded.pre_h, pre_h), pre_d=COALESCE(excluded.pre_d, pre_d),
             pre_a=COALESCE(excluded.pre_a, pre_a), pre_src=COALESCE(excluded.pre_src, pre_src),
             cl_h=COALESCE(excluded.cl_h, cl_h), cl_d=COALESCE(excluded.cl_d, cl_d),
             cl_a=COALESCE(excluded.cl_a, cl_a), cl_src=COALESCE(excluded.cl_src, cl_src),
             best_h=COALESCE(excluded.best_h, best_h), best_d=COALESCE(excluded.best_d, best_d),
             best_a=COALESCE(excluded.best_a, best_a), avg_h=COALESCE(excluded.avg_h, avg_h),
             avg_d=COALESCE(excluded.avg_d, avg_d), avg_a=COALESCE(excluded.avg_a, avg_a),
             updated_at=excluded.updated_at""",
        (comp, home_id, away_id, utc[:10], *(pre or (None,) * 3), ps, *(cl or (None,) * 3), cs, now,
         *(best or (None,) * 3), *(avg or (None,) * 3)))
    if any(ou):
        vals = [x for part in ou for x in (part or (None, None))]
        con.execute(f"""UPDATE odds SET {", ".join(f"{c}=COALESCE(?, {c})" for c in OU_COLS)}
                        WHERE competition=? AND home_id=? AND away_id=? AND day=?""",
                    (*vals, comp, home_id, away_id, utc[:10]))
    return True


def by_match(con):
    """{id meczu: {"pre", "closing", "best", "avg": [1,X,2] | None, "src": ...}}."""
    table = {}
    for r in con.execute("SELECT * FROM odds"):
        table.setdefault((r["competition"], r["home_id"], r["away_id"]), []).append(dict(r))
    if not table:
        return {}
    out = {}
    for m in con.execute("SELECT id, competition, home_id, away_id, utc_date FROM matches"):
        cands = table.get((m["competition"], m["home_id"], m["away_id"]))
        if not cands:
            continue
        d = date.fromisoformat(m["utc_date"][:10])
        best = min(cands, key=lambda o: abs((date.fromisoformat(o["day"]) - d).days))
        if abs((date.fromisoformat(best["day"]) - d).days) > 2:
            continue
        pre = [best["pre_h"], best["pre_d"], best["pre_a"]] if best["pre_h"] else None
        cl = [best["cl_h"], best["cl_d"], best["cl_a"]] if best["cl_h"] else None
        top = [best["best_h"], best["best_d"], best["best_a"]] if best["best_h"] else None
        avg = [best["avg_h"], best["avg_d"], best["avg_a"]] if best.get("avg_h") else None
        pair = lambda a, b: [best[a], best[b]] if best.get(a) and best.get(b) else None
        out[m["id"]] = {"pre": pre, "closing": cl, "best": top, "avg": avg, "src": best["pre_src"] or best["cl_src"],
                        "ou_pre": pair("ou_pre_o", "ou_pre_u"), "ou_best": pair("ou_best_o", "ou_best_u"),
                        "ou_closing": pair("ou_cl_o", "ou_cl_u")}
    return out


def map_teams(csv_rows, db_rows):
    """Nazwy drużyn z football-data.co.uk -> id drużyn z football-data.org, bez słownika nazw:
    mecze o tym samym wyniku rozegrane tego samego dnia (±1) „głosują” na pary nazwa–id.
    csv_rows: [(dzień 'RRRR-MM-DD', gospodarz, gość, gole_g, gole_a)], db_rows: [(dzień, id_g, id_a, gole_g, gole_a)]."""
    idx = {}
    for day, h, a, hg, ag in db_rows:
        idx.setdefault((day, hg, ag), []).append((h, a))
    votes = {}
    for day, h, a, hg, ag in csv_rows:
        d = date.fromisoformat(day)
        cands = [c for k in (-1, 0, 1) for c in idx.get((date.fromordinal(d.toordinal() + k).isoformat(), hg, ag), [])]
        for hid, aid in cands:
            for name, tid in ((h, hid), (a, aid)):
                v = votes.setdefault(name, {})
                v[tid] = v.get(tid, 0) + 1 / len(cands)
    out = {}
    for name, v in votes.items():
        ranked = sorted(v.items(), key=lambda kv: -kv[1])
        best, second = ranked[0], ranked[1][1] if len(ranked) > 1 else 0
        if best[1] >= 2 and best[1] >= 2 * second:
            out[name] = (best[0], best[1])
    # jedno id = jedna nazwa (zostaje ta z większą liczbą głosów)
    owner = {}
    for name, (tid, score) in out.items():
        if tid not in owner or score > out[owner[tid]][1]:
            owner[tid] = name
    return {name: tid for name, (tid, _) in out.items() if owner[tid] == name}
