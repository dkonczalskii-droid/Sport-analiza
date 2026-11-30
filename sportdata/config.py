"""Konfiguracja: ligi, okna czasowe, parametry modelu."""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DB_PATH = Path(os.environ.get("SPORTDATA_DB", ROOT / "data" / "sport.db"))
DOCS_DIR = ROOT / "docs"
VENUES_OVERRIDE = ROOT / "data" / "venues.json"

# Kody football-data.org (darmowy plan) -> id ligi w API-Football (kontuzje, opcjonalnie)
LEAGUES = {
    "PL":  {"name": "Premier League",      "country": "gb", "apifootball": 39},
    "PD":  {"name": "LaLiga",              "country": "es", "apifootball": 140},
    "SA":  {"name": "Serie A",             "country": "it", "apifootball": 135},
    "BL1": {"name": "Bundesliga",          "country": "de", "apifootball": 78},
    "FL1": {"name": "Ligue 1",             "country": "fr", "apifootball": 61},
    "DED": {"name": "Eredivisie",          "country": "nl", "apifootball": 88},
    "PPL": {"name": "Primeira Liga",       "country": "pt", "apifootball": 94},
    "ELC": {"name": "Championship",        "country": "gb", "apifootball": 40},
    "CL":  {"name": "Liga Mistrzów",       "country": None, "apifootball": 2},
}

FOOTBALL_DATA_TOKEN = os.environ.get("FOOTBALL_DATA_TOKEN", "")
APIFOOTBALL_KEY = os.environ.get("APIFOOTBALL_KEY", "")  # opcjonalny – kontuzje

USER_AGENT = "sportdata-personal-app/1.0"

# Pogoda: dla ilu dni wstecz / naprzód pobierać prognozę/obserwację
WEATHER_DAYS_BACK = 3
WEATHER_DAYS_AHEAD = 10

# Model
MODEL_HALF_LIFE_DAYS = 240      # waga meczu spada o połowę co tyle dni
MODEL_PRIOR_MATCHES = 4         # "wirtualne" mecze ściągające nowe drużyny do średniej
MODEL_MAX_GOALS = 10
UPCOMING_DAYS = 10              # ile dni naprzód pokazywać prognozy


def iso(dt):
    """Format dat jak w football-data.org (porównywalny tekstowo w SQLite)."""
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")
