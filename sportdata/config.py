"""Konfiguracja: ligi, okna czasowe, parametry modelu."""
import json
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DB_PATH = Path(os.environ.get("SPORTDATA_DB", ROOT / "data" / "sport.db"))
DOCS_DIR = ROOT / "docs"
VENUES_OVERRIDE = ROOT / "data" / "venues.json"

LEAGUES_FILE = ROOT / "data" / "leagues.json"
SOURCES = ("football-data.org", "football-data.co.uk", "openligadb")


def load_leagues(path=LEAGUES_FILE):
    """Ligi z data/leagues.json (lista "ligi") -> {kod: {name, country, source, apifootball}}.
    Plik jest edytowany ręcznie na github.com, więc błędy opisujemy po polsku."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        raise SystemExit(f"Błąd w {path.name}, wiersz {e.lineno}: {e.msg} (np. brak przecinka lub cudzysłowu).")
    out = {}
    for lg in data["ligi"]:
        code, src = lg.get("code"), lg.get("source", "football-data.org")
        if not code or not lg.get("name"):
            raise SystemExit(f"Błąd w {path.name}: każda liga musi mieć \"code\" i \"name\" ({lg}).")
        if src not in SOURCES:
            raise SystemExit(f"Błąd w {path.name}: liga {code} ma nieznane źródło \"{src}\". Dozwolone: {', '.join(SOURCES)}.")
        if lg.get("terminarz") is not None and (not isinstance(lg["terminarz"], dict) or len(lg["terminarz"]) != 1
                                                or next(iter(lg["terminarz"])) not in ("openligadb", "fixturedownload", "thesportsdb")):
            raise SystemExit(f"Błąd w {path.name}: liga {code} ma złe pole \"terminarz\" ({lg['terminarz']}). "
                             'Przykład: {"openligadb": "bl2"}, {"fixturedownload": "super-lig"} albo {"thesportsdb": 4422}.')
        if src == "openligadb" and not lg.get("openligadb"):
            raise SystemExit(f"Błąd w {path.name}: liga {code} ze źródła openligadb potrzebuje pola \"openligadb\", "
                             'np. "uel{sezon}".')
        if code in out:
            raise SystemExit(f"Błąd w {path.name}: liga {code} jest na liście dwa razy.")
        out[code] = {"name": lg["name"], "country": lg.get("country"), "source": src,
                     "apifootball": lg.get("apifootball"), "terminarz": lg.get("terminarz"),
                     "openligadb": lg.get("openligadb"), "puchar": bool(lg.get("puchar")) or src == "openligadb"}
    return out


LEAGUES = load_leagues()

FOOTBALL_DATA_TOKEN = os.environ.get("FOOTBALL_DATA_TOKEN", "")
APIFOOTBALL_KEY = os.environ.get("APIFOOTBALL_KEY", "")  # opcjonalny – kontuzje
PROPLINE_API_KEY = os.environ.get("PROPLINE_API_KEY", "")  # opcjonalny – kursy STS/Fortuny i Pinnacle (dziennik)
ODDS_API_KEY = os.environ.get("ODDS_API_KEY", "")  # opcjonalny – kursy pucharów z The Odds API (darmowy plan)

USER_AGENT = "sportdata-personal-app/1.0"

# Pogoda: dla ilu dni wstecz / naprzód pobierać prognozę/obserwację
WEATHER_DAYS_BACK = 3
WEATHER_DAYS_AHEAD = 10

# Model
MODEL_HALF_LIFE_DAYS = 240      # waga meczu spada o połowę co tyle dni
MODEL_PRIOR_MATCHES = 4         # "wirtualne" mecze ściągające nowe drużyny do średniej
MODEL_MAX_GOALS = 10
MODEL_LEAGUE_PRIOR = 20.0      # μ i H każdej ligi ściągane do wspólnych (siła w oczekiwanych golach)
MODEL_GOALS_SHRINK = 0.8       # suma oczekiwanych goli T → s·T^0,8: ściąga skrajne mecze do średniej (1 = bez zmian)
UPCOMING_DAYS = 10              # ile dni naprzód pokazywać prognozy


def iso(dt):
    """Format dat jak w football-data.org (porównywalny tekstowo w SQLite)."""
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")
