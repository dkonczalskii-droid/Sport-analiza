"""Puchary europejskie z OpenLigaDB (https://www.openligadb.de, licencja ODbL, bez klucza): Liga Europy (uel2026),
Liga Konferencji (uecl2026). W data/leagues.json: {"source": "openligadb", "openligadb": "uel{sezon}"}.

OpenLigaDB podaje niemieckie nazwy klubów ("Juventus Turin", "AC Mailand"). Dopasowujemy je do drużyn, które już
są w bazie z lig krajowych, żeby model znał ich siłę; kluby spoza naszych lig dostają własne id
(model zna je tylko z meczów pucharowych, więc prognozy dla nich są ostrożniejsze, bliżej średniej)."""
from datetime import datetime, timedelta, timezone
from ..config import LEAGUES, iso
from ..http import get_json
from .football_data_csv import match_id, team_id
from .schedules import _norm

# nazwa z OpenLigaDB (po _norm) -> nazwa lub skrót w bazie; None = na pewno nie ma jej w naszych ligach
ALIASES = {
    "mailand": "Milan",                 # "AC Mailand" (AC wycina _norm)
    "inter club d escaldes": None,      # nie Inter Mediolan
    "olympiakos piraus": "Olympiakos",
    "benfica lissabon": "SL Benfica",
    "stade rennes": "Stade Rennais",
    "sparta prag": None,                # nie Sparta Rotterdam
    "red bull salzburg": None,
}


def _tokens(s):
    return set(_norm(s).split())


def map_teams(con, teams, now):
    """{nazwa OpenLigaDB: id drużyny w bazie albo None}. Kandydaci: drużyny z meczów z ostatnich 400 dni
    (bez samych pucharów z OpenLigaDB). Drużyna pasuje, gdy wszystkie słowa jej nazwy albo skrótu są w nazwie
    z OpenLigaDB; wygrywa dopasowanie z największą liczbą słów, a remis = brak dopasowania."""
    cup_codes = [c for c, lg in LEAGUES.items() if lg["source"] == "openligadb"] or [""]
    rows = con.execute(
        f"""SELECT DISTINCT t.id, t.name, t.short_name FROM teams t JOIN matches m ON t.id IN (m.home_id, m.away_id)
            WHERE m.utc_date > ? AND m.competition NOT IN ({",".join("?" * len(cup_codes))})""",
        (iso(now - timedelta(days=400)), *cup_codes)).fetchall()
    by_name = {}
    for r in rows:
        for n in (r["name"], r["short_name"]):
            if n:
                by_name.setdefault(_norm(n), r["id"])
    out = {}
    for name, short in teams:
        n = _norm(name)
        if n in ALIASES:
            out[name] = by_name.get(_norm(ALIASES[n])) if ALIASES[n] else None
            continue
        if n in by_name:
            out[name] = by_name[n]
            continue
        words = _tokens(name) | _tokens(short)
        best, score, tie = None, 0, False
        for r in rows:
            s = max((len(t) for t in (_tokens(r["name"]), _tokens(r["short_name"])) if t and t <= words), default=0)
            if s > score:
                best, score, tie = r["id"], s, False
            elif s and s == score and r["id"] != best:
                tie = True
        out[name] = None if tie else best
    return out


def fetch_cup(con, code, season):
    """Cały sezon pucharu (faza ligowa i pucharowa): zapowiedzi + wyniki."""
    shortcut = LEAGUES[code]["openligadb"].replace("{sezon}", str(season))
    rows = get_json(f"https://api.openligadb.de/getmatchdata/{shortcut}/{season}",
                    rate_key="openligadb", min_interval=1.0) or []
    now = datetime.now(timezone.utc)
    names, icons = {}, {}
    for m in rows:
        for t in (m.get("team1") or {}, m.get("team2") or {}):
            if t.get("teamName"):
                names[t["teamName"]] = t.get("shortName") or ""
                icons[t["teamName"]] = t.get("teamIconUrl")
    mapped = map_teams(con, names.items(), now)
    ids = {}
    for name, short in names.items():
        ids[name] = mapped.get(name) or team_id("uefa", name)
        if not mapped.get(name):
            con.execute("""INSERT INTO teams (id, name, short_name, crest) VALUES (?,?,?,?)
                           ON CONFLICT(id) DO NOTHING""",
                        (ids[name], name, short or name, icons.get(name)))
    stamp = now.isoformat(timespec="seconds")
    con.execute("DELETE FROM matches WHERE competition=? AND status!='FINISHED'", (code,))
    n = 0
    for m in rows:
        home, away = (m.get("team1") or {}).get("teamName"), (m.get("team2") or {}).get("teamName")
        utc = (m.get("matchDateTimeUTC") or "")[:19] + "Z"
        if not home or not away or len(utc) != 20:
            continue
        final = [r for r in m.get("matchResults") or [] if r.get("resultTypeID") == 2]
        half = [r for r in m.get("matchResults") or [] if r.get("resultTypeID") == 1]
        done = bool(m.get("matchIsFinished")) and bool(final)
        if not done and utc < iso(now):
            continue  # rozegrany, wyniku jeszcze nie ma
        group = m.get("group") or {}
        con.execute(
            """INSERT INTO matches (id, competition, season, matchday, stage, utc_date, status,
                   home_id, away_id, home_goals, away_goals, ht_home, ht_away, updated_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)
               ON CONFLICT(id) DO UPDATE SET utc_date=excluded.utc_date, status=excluded.status,
                   home_id=excluded.home_id, away_id=excluded.away_id,
                   home_goals=excluded.home_goals, away_goals=excluded.away_goals,
                   ht_home=excluded.ht_home, ht_away=excluded.ht_away, updated_at=excluded.updated_at
               WHERE matches.status != 'FINISHED' OR excluded.status = 'FINISHED'""",
            (match_id(code, m.get("matchID") or utc[:10], home, away), code, season, group.get("groupOrderID"),
             group.get("groupName"), utc, "FINISHED" if done else "TIMED", ids[home], ids[away],
             final[0]["pointsTeam1"] if done else None, final[0]["pointsTeam2"] if done else None,
             half[0]["pointsTeam1"] if done and half else None, half[0]["pointsTeam2"] if done and half else None,
             stamp))
        n += 1
    con.commit()
    known = sum(1 for v in mapped.values() if v)
    return f"{n} meczów, {known}/{len(names)} drużyn znanych z lig krajowych"
