"""Wyniki i terminarz z football-data.org (darmowy plan: 10 zapytań/min, główne ligi europejskie).
Dokumentacja: https://www.football-data.org/documentation/quickstart"""
from datetime import datetime, timezone
from ..config import FOOTBALL_DATA_TOKEN, LEAGUES
from ..http import get_json

BASE = "https://api.football-data.org/v4"
FINAL = ("FINISHED", "AWARDED")   # statusy, które mogą zastąpić zakończony mecz


def _get(path, params=None):
    if not FOOTBALL_DATA_TOKEN:
        raise RuntimeError("Brak FOOTBALL_DATA_TOKEN (sekret w GitHub → Settings → Secrets).")
    return get_json(f"{BASE}{path}", params=params,
                    headers={"X-Auth-Token": FOOTBALL_DATA_TOKEN},
                    rate_key="football-data", min_interval=6.5)


def _upsert_team(con, t, country):
    con.execute(
        """INSERT INTO teams (id, name, short_name, tla, crest, country) VALUES (?,?,?,?,?,?)
           ON CONFLICT(id) DO UPDATE SET name=excluded.name, short_name=excluded.short_name,
             tla=excluded.tla, crest=excluded.crest, country=COALESCE(teams.country, excluded.country)""",
        (t["id"], t.get("name"), t.get("shortName"), t.get("tla"), t.get("crest"), country))


def fetch_teams(con, code):
    """Dane klubów (stadion, adres) – potrzebne do geolokalizacji i pogody."""
    data = _get(f"/competitions/{code}/teams")
    country = LEAGUES[code]["country"]
    for t in data.get("teams", []):
        _upsert_team(con, t, country)
        con.execute("UPDATE teams SET venue=?, address=? WHERE id=?",
                    (t.get("venue"), t.get("address"), t["id"]))
    con.commit()
    return len(data.get("teams", []))


def fetch_matches(con, code, season=None):
    """Wszystkie mecze sezonu (rozegrane i zaplanowane). season=None → bieżący."""
    params = {"season": season} if season else None
    data = _get(f"/competitions/{code}/matches", params)
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    country = LEAGUES[code]["country"]
    finished = {r[0] for r in con.execute(
        "SELECT id FROM matches WHERE competition=? AND status='FINISHED'", (code,))}
    n = kept = 0
    for m in data.get("matches", []):
        home, away = m.get("homeTeam") or {}, m.get("awayTeam") or {}
        if not home.get("id") or not away.get("id"):
            continue  # np. faza pucharowa bez ustalonych par
        _upsert_team(con, home, country)
        _upsert_team(con, away, country)
        ft = (m.get("score") or {}).get("fullTime") or {}
        ht = (m.get("score") or {}).get("halfTime") or {}
        season_start = ((m.get("season") or {}).get("startDate") or "0000")[:4]
        if m["id"] in finished and m["status"] not in FINAL:
            kept += 1
        con.execute(
            """INSERT INTO matches (id, competition, season, matchday, stage, utc_date, status,
                   home_id, away_id, home_goals, away_goals, ht_home, ht_away, updated_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)
               ON CONFLICT(id) DO UPDATE SET utc_date=excluded.utc_date, status=excluded.status,
                   home_goals=excluded.home_goals, away_goals=excluded.away_goals,
                   ht_home=excluded.ht_home, ht_away=excluded.ht_away, updated_at=excluded.updated_at
               -- 3.12.2026 API oddało 8 rozegranych meczów PL jako TIMED bez wyniku i skasowało wyniki:
               -- zakończonego meczu nie cofamy do „nierozegranego”
               WHERE matches.status != 'FINISHED' OR excluded.status IN ('FINISHED', 'AWARDED')""",
            (m["id"], code, int(season_start), m.get("matchday"), m.get("stage"), m["utcDate"],
             m["status"], home["id"], away["id"], ft.get("home"), ft.get("away"),
             ht.get("home"), ht.get("away"), now))
        n += 1
    con.commit()
    if kept:
        print(f"  ⚠ {code}: football-data.org podało {kept} rozegranych meczów jako nierozegrane – zostawiam wyniki z bazy")
    return n
