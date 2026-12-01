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


def _get(path):
    return get_text(f"{BASE}/{path}", rate_key="football-data.co.uk", min_interval=2.0)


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
