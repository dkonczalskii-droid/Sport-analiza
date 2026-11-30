"""Baza SQLite – jeden plik, trzymany w repozytorium (data/sport.db)."""
import sqlite3
from .config import DB_PATH

SCHEMA = """
CREATE TABLE IF NOT EXISTS teams (
    id INTEGER PRIMARY KEY,           -- id z football-data.org
    name TEXT, short_name TEXT, tla TEXT, crest TEXT,
    venue TEXT, address TEXT, country TEXT,
    lat REAL, lon REAL, geo_status TEXT  -- ok / failed / manual
);
CREATE TABLE IF NOT EXISTS matches (
    id INTEGER PRIMARY KEY,
    competition TEXT, season INTEGER, matchday INTEGER, stage TEXT,
    utc_date TEXT, status TEXT,
    home_id INTEGER, away_id INTEGER,
    home_goals INTEGER, away_goals INTEGER,
    ht_home INTEGER, ht_away INTEGER,
    updated_at TEXT
);
CREATE INDEX IF NOT EXISTS ix_matches_date ON matches(utc_date);
CREATE TABLE IF NOT EXISTS weather (
    match_id INTEGER PRIMARY KEY,
    temp_c REAL, precip_mm REAL, wind_kmh REAL, weather_code INTEGER,
    kind TEXT,                       -- forecast / observed
    fetched_at TEXT
);
CREATE TABLE IF NOT EXISTS injuries (
    team_name TEXT, player TEXT, type TEXT, reason TEXT,
    fixture_date TEXT, league TEXT, fetched_at TEXT,
    PRIMARY KEY (team_name, player, fixture_date)
);
-- Prognozy zapisywane PRZED meczem – uczciwa ocena skuteczności modelu
CREATE TABLE IF NOT EXISTS predictions (
    match_id INTEGER PRIMARY KEY,
    p_home REAL, p_draw REAL, p_away REAL,
    exp_home REAL, exp_away REAL,
    p_over25 REAL, p_btts REAL, top_score TEXT,
    created_at TEXT
);
"""


def connect(path=DB_PATH):
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path)
    con.row_factory = sqlite3.Row
    con.executescript(SCHEMA)
    return con
