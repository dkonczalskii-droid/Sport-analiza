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
    created_at TEXT,
    m_home REAL, m_draw REAL, m_away REAL,   -- sam model; p_* = prognoza łączona z kursami (gdy były)
    blend_w REAL,                            -- waga modelu w prognozie łączonej (1 = bez kursów)
    model_version TEXT,                      -- wersja modelu (model.version()); NULL = sprzed wersjonowania
    odds_h REAL, odds_d REAL, odds_a REAL,   -- kurs „pre” (średnia rynku) z chwili prognozy – do CLV
    mkt_src TEXT                             -- skąd rynek w prognozie łączonej: pinnacle / pl / avg / sily (siły z kursów, mecz bez kursu) / NULL (sam model)
);
-- Historia prognoz: każda NOWA prognoza (inna wersja modelu albo inne liczby) dopisywana, nigdy nadpisywana.
-- `predictions` trzyma ostatnią prognozę sprzed startu, a tu zostaje cały ślad, łącznie ze starszymi wersjami.
CREATE TABLE IF NOT EXISTS prediction_log (
    match_id INTEGER, created_at TEXT, model_version TEXT,
    p_home REAL, p_draw REAL, p_away REAL, m_home REAL, m_draw REAL, m_away REAL, blend_w REAL,
    exp_home REAL, exp_away REAL, p_over25 REAL,
    odds_h REAL, odds_d REAL, odds_a REAL,
    PRIMARY KEY (match_id, created_at)
);
CREATE INDEX IF NOT EXISTS ix_prediction_log_ver ON prediction_log(model_version);
-- Wersje modelu: kiedy pierwszy i ostatni raz liczyły prognozy, krótki opis zmiany
CREATE TABLE IF NOT EXISTS model_versions (
    version TEXT PRIMARY KEY, first_seen TEXT, last_seen TEXT, notes TEXT
);
-- Kursy 1X2 z football-data.co.uk (przed meczem i zamknięcia); do meczu dopasowywane po dniu ±2
CREATE TABLE IF NOT EXISTS odds (
    competition TEXT, home_id INTEGER, away_id INTEGER, day TEXT,
    pre_h REAL, pre_d REAL, pre_a REAL, pre_src TEXT,
    cl_h REAL, cl_d REAL, cl_a REAL, cl_src TEXT,
    updated_at TEXT,
    best_h REAL, best_d REAL, best_a REAL,   -- najlepszy kurs w pliku (MaxH…) z chwili „pre”
    avg_h REAL, avg_d REAL, avg_a REAL,      -- średni kurs rynku (AvgH…) z chwili „pre” – odniesienie dla value
    ou_pre_o REAL, ou_pre_u REAL, ou_best_o REAL, ou_best_u REAL, ou_cl_o REAL, ou_cl_u REAL,  -- Over/Under 2,5
    PRIMARY KEY (competition, home_id, away_id, day)
);
-- Typy value zapisane w chwili, gdy się pojawiły (przed meczem) – uczciwy bilans „na żywo”
CREATE TABLE IF NOT EXISTS value_bets (
    match_id INTEGER PRIMARY KEY,
    created_at TEXT, pick INTEGER,           -- 0/1/2 = 1/X/2
    prob REAL, odds REAL, odds_max REAL, ev REAL,  -- prognoza, kurs odniesienia, najlepszy kurs, przewaga
    model_version TEXT,
    book TEXT                                -- od 2026.12.5: polski bukmacher z kursem odniesienia (do 2026.12.4 kurs = średnia rynku)
);
-- Wirtualny dziennik typów (bez pieniędzy, sportdata/journal.py): typ zapisany raz, przed meczem
CREATE TABLE IF NOT EXISTS journal (
    match_id INTEGER, strategy TEXT,         -- sposób typowania: shop / korekta
    created_at TEXT, pick INTEGER,           -- 0/1/2 = 1/X/2
    prob REAL, odds REAL, ev REAL,           -- uczciwa szansa, najlepszy kurs z tej chwili, przewaga
    src TEXT,                                -- skąd uczciwa cena: PS = Pinnacle, Avg = średnia rynku; „pl”: bukmacher
    PRIMARY KEY (match_id, strategy)
);
-- Kursy z PropLine (sources/propline.py): OSTATNI odczyt przed meczem, nadpisywany (bez historii – regulamin).
-- Najlepszy kurs polskich bukmacherów (który bukmacher) i uczciwe szanse z Pinnacle bez marży.
CREATE TABLE IF NOT EXISTS pl_odds (
    match_id INTEGER PRIMARY KEY,
    first_seen TEXT, updated_at TEXT, kickoff TEXT, n_books INTEGER,
    pl_h REAL, pl_d REAL, pl_a REAL,
    book_h TEXT, book_d TEXT, book_a TEXT,
    fair_h REAL, fair_d REAL, fair_a REAL,
    sts_h REAL, sts_d REAL, sts_a REAL,      -- kurs STS (Mój kupon: kurs u bukmachera właściciela)
    sport TEXT, event_id TEXT,               -- wydarzenie w PropLine (do zapytania o rynki dodatkowe)
    fair_at TEXT,                            -- kiedy odczytano Pinnacle (fair_*); wiek świeżości liczony od tej chwili
    plf_h REAL, plf_d REAL, plf_a REAL,      -- uczciwe szanse z kursów polskich bukmacherów (propline.consensus)
    fortuna_h REAL, fortuna_d REAL, fortuna_a REAL   -- kurs Fortuny (porównanie STS / Fortuna z uczciwą ceną)
);
-- Rynki dodatkowe z PropLine (sources/propline_rynki.py): gole O/U, obie strzelą, podwójna szansa, rożne, kartki.
-- Też tylko OSTATNI odczyt przed meczem. side: 0 = Over/Tak/1X, 1 = Under/Nie/12, 2 = X2.
CREATE TABLE IF NOT EXISTS pl_props (
    match_id INTEGER, market TEXT, line REAL, side INTEGER,
    updated_at TEXT,
    pl REAL, book TEXT,      -- najlepszy kurs polskiego bukmachera
    sts REAL,                -- kurs STS
    pin REAL, fair REAL,     -- kurs Pinnacle i jego uczciwa szansa (bez marży)
    PRIMARY KEY (match_id, market, line, side)
);
-- Statystyki rozegranych meczów z football-data.co.uk (sportdata/markets.py): rożne, kartki, faule, strzały.
-- Klucz jak w `odds`; do meczu dopasowywane po dniu ±2. Ekstraklasa i puchary tych danych nie mają.
CREATE TABLE IF NOT EXISTS match_stats (
    competition TEXT, home_id INTEGER, away_id INTEGER, day TEXT,
    hc INTEGER, ac INTEGER, hy INTEGER, ay INTEGER, hr INTEGER, ar INTEGER,
    hf INTEGER, af INTEGER, hs INTEGER, as_ INTEGER, referee TEXT,
    PRIMARY KEY (competition, home_id, away_id, day)
);
-- Prognozy sum (oczekiwane rożne, kartki, faule, strzały w meczu) zapisane PRZED meczem – tylko informacyjnie
CREATE TABLE IF NOT EXISTS stat_predictions (
    match_id INTEGER PRIMARY KEY, created_at TEXT,
    rozne REAL, kartki REAL, faule REAL, strzaly REAL
);
-- Nazwy drużyn z football-data.co.uk dla lig z football-data.org (do kursów z terminarza)
CREATE TABLE IF NOT EXISTS team_alias (
    competition TEXT, name TEXT, team_id INTEGER,
    PRIMARY KEY (competition, name)
);
"""


def connect(path=DB_PATH):
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path)
    con.row_factory = sqlite3.Row
    con.executescript(SCHEMA)
    # baza z gałęzi "data" bywa starsza od kodu: dopisujemy brakujące kolumny
    migrate(con, (("odds", ("best_h", "best_d", "best_a", "avg_h", "avg_d", "avg_a", "ou_pre_o", "ou_pre_u", "ou_best_o",
                            "ou_best_u", "ou_cl_o", "ou_cl_u")),
                  ("predictions", ("m_home", "m_draw", "m_away", "blend_w", "model_version", "odds_h", "odds_d", "odds_a", "mkt_src")),
                  ("value_bets", ("model_version", "book")),
                  ("pl_odds", ("sts_h", "sts_d", "sts_a", "sport", "event_id", "fair_at", "plf_h", "plf_d", "plf_a",
                              "fortuna_h", "fortuna_d", "fortuna_a"))))
    return con


TEXT_COLS = {"model_version", "mkt_src", "book", "sport", "event_id", "fair_at"}


def migrate(con, spec):
    """Dopisuje brakujące kolumny [(tabela, (kolumny…))]; kolumny z TEXT_COLS są tekstem, reszta liczbami."""
    for table, new in spec:
        cols = {r[1] for r in con.execute(f"PRAGMA table_info({table})")}
        for c in new:
            if c not in cols:
                con.execute(f"ALTER TABLE {table} ADD COLUMN {c} {'TEXT' if c in TEXT_COLS else 'REAL'}")
