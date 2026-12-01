"""Wyniki i terminarz z plików CSV football-data.co.uk (darmowe, bez klucza, tylko do użytku prywatnego).
Drugie źródło dla lig, których nie ma w darmowym planie football-data.org (np. Ekstraklasa, 2. Bundesliga).

Ograniczenia: wyniki aktualizowane ok. 2× w tygodniu (noc z niedzieli i ze środy), terminarz tylko na
najbliższą kolejkę (wtorek i piątek), brak adresów stadionów (pogoda tylko gdy miasto da się odczytać
z nazwy klubu albo z data/venues.json) i brak pucharów europejskich.
Opis kolumn: https://www.football-data.co.uk/notes.txt"""
import csv
import hashlib
import io
import re
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
from .. import odds
from ..config import LEAGUES
from ..http import get_text

BASE = "https://www.football-data.co.uk"
UK = ZoneInfo("Europe/London")  # godziny w plikach są czasem brytyjskim

# Ligi główne: jeden plik na sezon, mmz4281/2627/D2.csv
MAIN = {"E0", "E1", "E2", "E3", "EC", "SC0", "SC1", "SC2", "SC3", "D1", "D2", "I1", "I2",
        "SP1", "SP2", "F1", "F2", "N1", "B1", "P1", "T1", "G1"}
# Ligi dodatkowe: jeden plik ze wszystkimi sezonami, new/POL.csv; w terminarzu rozpoznawane po kraju
EXTRA = {"ARG": "Argentina", "AUT": "Austria", "BRA": "Brazil", "CHN": "China", "DNK": "Denmark",
         "FIN": "Finland", "IRL": "Ireland", "JPN": "Japan", "MEX": "Mexico", "NOR": "Norway",
         "POL": "Poland", "ROU": "Romania", "RUS": "Russia", "SWE": "Sweden", "SWZ": "Switzerland",
         "USA": "USA"}

# id drużyn i meczów: stały skrót z nazw, w zakresie nie kolidującym z id football-data.org
# (< 2^53, żeby JavaScript na stronie czytał je dokładnie)
ID_BASE = 10 ** 15


def _id(*parts):
    h = hashlib.sha1("|".join(str(p) for p in parts).encode()).hexdigest()
    return ID_BASE + int(h[:12], 16)


def _key(name):
    return re.sub(r"\s+", " ", (name or "").strip()).lower()


def team_id(country, name):
    # klucz: kraj + nazwa, więc drużyna zachowuje id po spadku/awansie między ligami z tego źródła
    return _id("team", country or "", _key(name))


def match_id(code, date, home, away):
    return _id("match", code, date, _key(home), _key(away))


# Te same pliki istnieją dla lig, które bierzemy z football-data.org – stąd tylko kursy bukmacherów
ODDS_DIV = {"PL": "E0", "ELC": "E1", "PD": "SP1", "SA": "I1", "BL1": "D1", "FL1": "F1", "DED": "N1", "PPL": "P1"}

_cache = {}


def _get(path):
    # fixtures.csv czyta i terminarz, i kursy – w jednym przebiegu pobieramy go raz
    if path not in _cache:
        _cache[path] = get_text(f"{BASE}/{path}", rate_key="football-data.co.uk", min_interval=2.0)
    return _cache[path]


def _rows(text):
    return [{(k or "").strip(): (v or "").strip() for k, v in r.items()}
            for r in csv.DictReader(io.StringIO(text))]


def _utc(date, time):
    """'23/08/26' lub '23/08/2026' + '14:30' (czas UK) -> '2026-08-23T13:30:00Z'."""
    d, m, y = date.split("/")
    y = int(y) + (2000 if len(y) == 2 else 0)
    hh, mm = (time or "15:00").split(":")[:2]
    local = datetime(y, int(m), int(d), int(hh), int(mm), tzinfo=UK)
    return local.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _int(v):
    try:
        return int(float(v))
    except (TypeError, ValueError):
        return None


def _season_path(season):
    return f"{season % 100:02d}{(season + 1) % 100:02d}"


def check_code(code):
    if code not in MAIN and code not in EXTRA:
        raise ValueError(f"football-data.co.uk nie ma ligi o kodzie {code}. "
                         f"Dostępne: {', '.join(sorted(MAIN | set(EXTRA)))}.")


def _upsert_team(con, name, country):
    tid = team_id(country, name)
    # brak adresu stadionu: nazwa klubu zwykle zawiera miasto ("Lech Poznan"), a geokodowanie
    # w weather.py szuka po adresie w obrębie kraju; nietrafione kluby po prostu nie mają pogody
    con.execute("""INSERT INTO teams (id, name, short_name, address, country) VALUES (?,?,?,?,?)
                   ON CONFLICT(id) DO NOTHING""", (tid, name, name, name, country))
    return tid


def _save(con, code, season, r, status, now):
    country = LEAGUES[code]["country"]
    home, away = r.get("HomeTeam") or r.get("Home"), r.get("AwayTeam") or r.get("Away")
    if not home or not away or not r.get("Date"):
        return False
    utc = _utc(r["Date"], r.get("Time"))
    hg = _int(r.get("FTHG", r.get("HG"))) if status == "FINISHED" else None
    ag = _int(r.get("FTAG", r.get("AG"))) if status == "FINISHED" else None
    if status == "FINISHED" and (hg is None or ag is None):
        return False  # mecz przełożony/odwołany: wiersz bez wyniku
    h_id, a_id = _upsert_team(con, home, country), _upsert_team(con, away, country)
    con.execute(
        """INSERT INTO matches (id, competition, season, matchday, stage, utc_date, status,
               home_id, away_id, home_goals, away_goals, ht_home, ht_away, updated_at)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)
           ON CONFLICT(id) DO UPDATE SET utc_date=excluded.utc_date, status=excluded.status,
               home_goals=excluded.home_goals, away_goals=excluded.away_goals,
               ht_home=excluded.ht_home, ht_away=excluded.ht_away, updated_at=excluded.updated_at
           -- zapowiedź z terminarza nie nadpisuje meczu, który ma już wynik
           WHERE matches.status != 'FINISHED' OR excluded.status = 'FINISHED'""",
        (match_id(code, utc[:10], home, away), code, season, None, "REGULAR_SEASON", utc, status,
         h_id, a_id, hg, ag, _int(r.get("HTHG")), _int(r.get("HTAG")), now))
    odds.save(con, code, utc, h_id, a_id, r, status == "FINISHED", now)
    return True


def fetch_results(con, code, season):
    """Rozegrane mecze sezonu `season` (rok startu, np. 2026 = 2026/27)."""
    check_code(code)
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    if code in MAIN:
        rows = [(season, r) for r in _rows(_get(f"mmz4281/{_season_path(season)}/{code}.csv"))]
    else:
        # jeden plik ze wszystkimi sezonami: "2026/2027" albo "2026" (ligi grające w roku kalendarzowym)
        rows = [(int(r["Season"][:4]), r) for r in _rows(_get(f"new/{code}.csv"))
                if r.get("Season", "")[:4].isdigit() and int(r["Season"][:4]) >= season]
    n = sum(_save(con, code, s, r, "FINISHED", now) for s, r in rows)
    con.commit()
    return n


def fetch_fixtures(con, codes, season):
    """Najbliższa kolejka dla wszystkich lig z tego źródła (2 pliki na cały przebieg)."""
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    main = [c for c in codes if c in MAIN]
    extra = {EXTRA[c]: c for c in codes if c in EXTRA}
    # stare zapowiedzi (przełożone, zmienione godziny) kasujemy – plik zawsze ma aktualną kolejkę
    con.executemany("DELETE FROM matches WHERE competition=? AND status!='FINISHED'", [(c,) for c in codes])
    n = 0
    if main:
        for r in _rows(_get("fixtures.csv")):
            if r.get("Div") in main:
                n += _save(con, r["Div"], season, r, "TIMED", now)
    if extra:
        for r in _rows(_get("new_league_fixtures.csv")):
            code = extra.get(r.get("Country"))
            if code:
                s = int(r["Season"][:4]) if r.get("Season", "")[:4].isdigit() else season
                n += _save(con, code, s, r, "TIMED", now)
    con.commit()
    return n


def fetch_odds(con, code, season):
    """Kursy dla ligi z football-data.org: plik sezonu z football-data.co.uk, drużyny dopasowane po wynikach."""
    div = ODDS_DIV[code]
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    rows = [r for r in _rows(_get(f"mmz4281/{_season_path(season)}/{div}.csv"))
            if r.get("HomeTeam") and r.get("AwayTeam") and r.get("Date")]
    played = [r for r in rows if _int(r.get("FTHG")) is not None and _int(r.get("FTAG")) is not None]
    db_rows = [(m["utc_date"][:10], m["home_id"], m["away_id"], m["home_goals"], m["away_goals"])
               for m in con.execute("""SELECT * FROM matches WHERE competition=? AND season=?
                                       AND status='FINISHED' AND home_goals IS NOT NULL""", (code, season))]
    names = odds.map_teams([(_utc(r["Date"], r.get("Time"))[:10], r["HomeTeam"], r["AwayTeam"],
                             _int(r["FTHG"]), _int(r["FTAG"])) for r in played], db_rows)
    con.executemany("INSERT OR REPLACE INTO team_alias VALUES (?,?,?)", [(code, n, t) for n, t in names.items()])
    missing = sorted({n for r in rows for n in (r["HomeTeam"], r["AwayTeam"])} - set(names))
    n = 0
    for r in rows:
        if r["HomeTeam"] in names and r["AwayTeam"] in names:
            n += odds.save(con, code, _utc(r["Date"], r.get("Time")), names[r["HomeTeam"]], names[r["AwayTeam"]],
                           r, _int(r.get("FTHG")) is not None and _int(r.get("FTAG")) is not None, now)
    con.commit()
    return f"{n} meczów z kursami" + (f", niedopasowane drużyny: {missing}" if missing else "")


def fetch_fixture_odds(con, codes):
    """Kursy przed meczem z terminarza football-data.co.uk (najbliższa kolejka), bez zapisu meczów:
    - ligi z football-data.org: nazwy drużyn z team_alias (dopasowane w fetch_odds),
    - ligi z CSV z pełnym terminarzem z innego źródła: id drużyn jak w football_data_csv."""
    alias = {(r["competition"], r["name"]): r["team_id"] for r in con.execute("SELECT * FROM team_alias")}
    main = {}
    for c in codes:
        if c in ODDS_DIV:
            main[ODDS_DIV[c]] = c
        elif c in MAIN:
            main[c] = c
    extra = {EXTRA[c]: c for c in codes if c in EXTRA}
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")

    def ids(code, home, away):
        if code in ODDS_DIV:
            return alias.get((code, home)), alias.get((code, away))
        country = LEAGUES[code]["country"]
        return team_id(country, home), team_id(country, away)

    n = 0
    for file, pick, h_col, a_col in (("fixtures.csv", lambda r: main.get(r.get("Div")), "HomeTeam", "AwayTeam"),
                                     ("new_league_fixtures.csv", lambda r: extra.get(r.get("Country")), "Home", "Away")):
        if (file == "fixtures.csv" and not main) or (file != "fixtures.csv" and not extra):
            continue
        for r in _rows(_get(file)):
            code = pick(r)
            if not code or not r.get("Date") or not r.get(h_col) or not r.get(a_col):
                continue
            h, a = ids(code, r[h_col], r[a_col])
            if h and a:
                n += odds.save(con, code, _utc(r["Date"], r.get("Time")), h, a, r, False, now)
    con.commit()
    return n
