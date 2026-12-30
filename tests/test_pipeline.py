import json
import os
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ["SPORTDATA_DB"] = str(Path(tempfile.mkdtemp()) / "test.db")

from sportdata import db, model as mdl, run  # noqa: E402
from tests.demo_data import fill  # noqa: E402


def spearman(a, b):
    ra = {k: i for i, k in enumerate(sorted(a, key=a.get))}
    rb = {k: i for i, k in enumerate(sorted(b, key=b.get))}
    n = len(a)
    return 1 - 6 * sum((ra[k] - rb[k]) ** 2 for k in a) / (n * (n * n - 1))


def test_all():
    con = db.connect(Path(os.environ["SPORTDATA_DB"]))
    truth = fill(con)
    now = datetime.now(timezone.utc)
    played = run.finished_matches(con)
    m = mdl.PoissonModel().fit(played, now)
    rho_att = spearman({t: truth[t][0] for t in truth}, m.att)
    rho_def = spearman({t: truth[t][1] for t in truth}, m.dfn)
    print(f"korelacja rang: atak {rho_att:.2f}, obrona {rho_def:.2f}; μ={m.mu:.2f} H={m.home_adv:.2f}")
    assert rho_att > 0.7 and rho_def > 0.5
    assert 1.1 < m.home_adv < 1.45

    p = m.predict(100, 101)
    assert abs(p["p_home"] + p["p_draw"] + p["p_away"] - 1) < 1e-9

    bt = mdl.backtest(played, now, weeks=8)
    print("backtest:", bt)
    assert bt["model"]["log_loss"] < bt["baseline"]["log_loss"]

    assert run.predict_upcoming(con, m, now) > 0
    from sportdata import sily
    rt = sily.MarketRatings().fit(played, now, sily.pl_fair_finished(con))
    assert run.predict_upcoming(con, m, now, 0.05, rt) > 0
    srcs = {r[0] for r in con.execute("SELECT mkt_src FROM predictions")}
    print("źródła rynku w prognozach:", srcs, "|", rt)
    from sportdata import dashboard
    out = dashboard.build(con, m, bt, now)
    html = (ROOT / "docs" / "index.html").read_text(encoding="utf-8")
    assert "/*__DATA__*/null" not in html and "Jan Kowalski" in html
    assert '"elim":{"x":' in html and '"elim":{"hist"' in html   # ✂️ eliminacja: przy meczach i parametry
    # aplikacja na telefon (PWA): pliki muszą leżeć w docs/, bo workflow publikuje cały katalog
    assert 'rel="manifest"' in html and 'rel="apple-touch-icon"' in html and "sw.js" in html
    import json
    man = json.loads((ROOT / "docs" / "manifest.webmanifest").read_text(encoding="utf-8"))
    for f in ["sw.js", "icons/apple-touch-icon.png"] + [i["src"] for i in man["icons"]]:
        assert (ROOT / "docs" / f).is_file(), f
    print(out)


def test_leagues_file():
    """data/leagues.json: poprawny plik, a błędy opisane zrozumiale (edytowany ręcznie na telefonie)."""
    from sportdata import config
    from sportdata.sources import football_data_csv as fdc
    assert "PL" in config.LEAGUES and config.LEAGUES["POL"]["source"] == "football-data.co.uk"
    data = json.loads(config.LEAGUES_FILE.read_text(encoding="utf-8"))
    for lg in data["ligi"] + data["mozliwe_ligi"]:   # każdy kod z pliku musi istnieć w swoim źródle
        if lg["source"] == "football-data.co.uk":
            fdc.check_code(lg["code"])
    bad = Path(tempfile.mkdtemp()) / "leagues.json"
    for text, needle in [('{"ligi": [{"code": "X", "name": "X"} {"code": "Y"}]}', "przecinka"),
                         ('{"ligi": [{"code": "X", "name": "X", "source": "abc"}]}', "nieznane źródło"),
                         ('{"ligi": [{"code": "X", "name": "X"}, {"code": "X", "name": "X"}]}', "dwa razy"),
                         ('{"ligi": [{"code": "X", "name": "X", "terminarz": {"espn": "x"}}]}', "terminarz")]:
        bad.write_text(text, encoding="utf-8")
        try:
            config.load_leagues(bad)
            raise AssertionError("powinien być błąd")
        except SystemExit as e:
            assert needle in str(e), e


MAIN_CSV = """Div,Date,Time,HomeTeam,AwayTeam,FTHG,FTAG,FTR,HTHG,HTAG,HTR,Referee,HS,AS,HF,AF,HC,AC,HY,AY,HR,AR,B365H
D2,01/08/2026,12:30,Hamburg,Hertha,2,1,H,1,0,H,,14,9,11,13,6,3,2,3,0,1,1.9
D2,08/08/2026,17:30,Hertha,Paderborn,0,0,D,0,0,D,,,,,,,,,,,,2.1
"""
EXTRA_CSV = """\ufeffCountry,League,Season,Date,Time,Home,Away,HG,AG,Res,PSCH
Poland,Ekstraklasa,2025/2026,20/05/2026,18:00,Legia,Lech Poznan,3,3,D,2.0
Poland,Ekstraklasa,2026/2027,18/07/2026,19:30,Lech Poznan,Legia,1,2,A,1.8
Poland,Ekstraklasa,2026/2027,25/07/2026,19:30,Legia,Rakow,,,,1.7
Poland,Ekstraklasa,2019/2020,25/07/2019,19:30,Legia,Rakow,1,0,H,1.7
"""
FIX_MAIN = """Div,Date,Time,HomeTeam,AwayTeam,Referee,B365H
D2,{d},12:30,Paderborn,Hamburg,,2.5
E0,{d},15:00,Arsenal,Chelsea,,1.5
"""
FIX_EXTRA = """Country,League,Date,Time,Home,Away,PSCH
Poland,Ekstraklasa,{d},18:00,Rakow,Lech Poznan,2.2
Poland,Ekstraklasa,18/07/2026,19:30,Lech Poznan,Legia,1.8
Sweden,Allsvenskan,{d},18:00,AIK,Malmo FF,2.2
"""


def test_csv_source():
    """Drugie źródło (football-data.co.uk) na plikach przykładowych, bez internetu."""
    from datetime import timedelta
    from sportdata.sources import football_data_csv as fdc
    d = (datetime.now(timezone.utc) + timedelta(days=3)).strftime("%d/%m/%y")
    files = {"mmz4281/2627/D2.csv": MAIN_CSV, "new/POL.csv": EXTRA_CSV,
             "fixtures.csv": FIX_MAIN.format(d=d), "new_league_fixtures.csv": FIX_EXTRA.format(d=d)}
    asked = []
    fdc._get = lambda path: asked.append(path) or files[path]
    con = db.connect(Path(tempfile.mkdtemp()) / "csv.db")

    assert fdc.fetch_results(con, "D2", 2026) == 2
    assert fdc.fetch_results(con, "POL", 2025) == 2        # 2019 pominięty, mecz bez wyniku pominięty
    assert fdc.fetch_results(con, "POL", 2025) == 2        # ponowny przebieg niczego nie dubluje
    assert fdc.fetch_fixtures(con, ["D2", "POL"], 2026) == 3  # bez E0 i Szwecji
    q = lambda sql, *a: con.execute(sql, a).fetchall()
    assert len(q("SELECT * FROM matches")) == 6
    # zapowiedź meczu, który ma już wynik, nie kasuje wyniku
    r = q("SELECT m.* FROM matches m JOIN teams h ON h.id=m.home_id WHERE h.name='Lech Poznan' AND m.season=2026")[0]
    assert r["status"] == "FINISHED" and (r["home_goals"], r["away_goals"]) == (1, 2)
    # czas UK -> UTC (lato: UTC+1) i sezon jako rok startu
    hamburg = q("SELECT * FROM matches WHERE competition='D2' AND season=2026 ORDER BY utc_date")[0]
    assert hamburg["utc_date"] == "2026-08-01T11:30:00Z" and hamburg["ht_home"] == 1
    assert {r["season"] for r in q("SELECT season FROM matches WHERE competition='POL'")} == {2025, 2026}
    # ta sama drużyna = to samo id w wynikach i terminarzu; id bezpieczne dla JavaScriptu
    assert len(q("SELECT * FROM teams WHERE name='Legia'")) == 1
    # rożne, kartki, faule, strzały (markets.py): tylko wiersz z kompletem kolumn; Ekstraklasa ich nie ma
    st = q("SELECT * FROM match_stats")
    assert len(st) == 1 and (st[0]["hc"], st[0]["ac"], st[0]["hy"], st[0]["ay"], st[0]["as_"]) == (6, 3, 2, 3, 9)
    assert all(fdc.ID_BASE <= r["id"] < 2 ** 53 for r in q("SELECT id FROM matches UNION SELECT id FROM teams"))
    # ponowny terminarz (np. przełożony mecz) nie zostawia starych zapowiedzi
    files["fixtures.csv"] = "Div,Date,Time,HomeTeam,AwayTeam\n"
    fdc.fetch_fixtures(con, ["D2", "POL"], 2026)
    assert not q("SELECT * FROM matches WHERE competition='D2' AND status!='FINISHED'")
    assert len(q("SELECT * FROM matches WHERE competition='POL' AND status='TIMED'")) == 1
    try:
        fdc.check_code("XYZ")
        raise AssertionError("powinien być błąd")
    except ValueError:
        pass
    print("football-data.co.uk:", len(q("SELECT * FROM matches")), "meczów,", len(asked), "pobrań")


def test_schedules():
    """Pełny terminarz z OpenLigaDB / Fixture Download, dopasowany do drużyn z football-data.co.uk."""
    from datetime import timedelta
    from sportdata import config
    from sportdata.sources import football_data_csv as fdc, schedules
    now = datetime.now(timezone.utc)
    z = lambda d: (now + timedelta(days=d)).strftime("%Y-%m-%dT%H:00:00Z")
    con = db.connect(Path(tempfile.mkdtemp()) / "sched.db")
    fdc._get = lambda path: {"mmz4281/2627/D2.csv": MAIN_CSV}[path]
    fdc.fetch_results(con, "D2", 2026)                       # Hamburg, Hertha, Paderborn w bazie
    olg = [  # format api.openligadb.de/getmatchdata/bl2/2026
        {"matchDateTimeUTC": "2026-08-01T11:30:00Z", "matchIsFinished": True, "group": {"groupOrderID": 1},
         "team1": {"teamName": "Hamburger SV"}, "team2": {"teamName": "Hertha BSC"},
         "matchResults": [{"resultTypeID": 1, "pointsTeam1": 1, "pointsTeam2": 0},
                          {"resultTypeID": 2, "pointsTeam1": 2, "pointsTeam2": 1}]},
        {"matchDateTimeUTC": z(-2), "matchIsFinished": True, "group": {"groupOrderID": 14},
         "team1": {"teamName": "SC Paderborn 07"}, "team2": {"teamName": "Hertha BSC"},
         "matchResults": [{"resultTypeID": 2, "pointsTeam1": 0, "pointsTeam2": 3}]},
        {"matchDateTimeUTC": z(-1), "matchIsFinished": False, "group": {"groupOrderID": 14},
         "team1": {"teamName": "Hertha BSC"}, "team2": {"teamName": "Hamburger SV"}, "matchResults": []},
        {"matchDateTimeUTC": z(4), "matchIsFinished": False, "group": {"groupOrderID": 15},
         "team1": {"teamName": "Hamburger SV"}, "team2": {"teamName": "SC Paderborn 07"}, "matchResults": []},
        {"matchDateTimeUTC": z(5), "matchIsFinished": False, "group": {"groupOrderID": 15},
         "team1": {"teamName": "Nowy Klub"}, "team2": {"teamName": "Hertha BSC"}, "matchResults": []},
    ]
    schedules.get_json = lambda url, **kw: olg
    config.LEAGUES["D2"]["terminarz"] = {"openligadb": "bl2"}
    assert schedules.fetch_schedule(con, "D2", 2026) == 3   # bez meczu bez wyniku w przeszłości i bez Nowego Klubu
    q = lambda sql, *a: con.execute(sql, a).fetchall()
    assert len(q("SELECT * FROM matches WHERE competition='D2' AND status='FINISHED'")) == 3  # 2 z CSV + 1 świeży
    up = q("SELECT * FROM matches WHERE status='TIMED'")
    assert len(up) == 1 and up[0]["matchday"] == 15
    assert up[0]["home_id"] == fdc.team_id("de", "Hamburg")          # te same drużyny co w CSV → model je zna
    assert len(q("SELECT * FROM teams")) == 3
    # wynik z CSV dla meczu z terminarza trafia w ten sam wiersz (to samo id)
    hsv = q("SELECT * FROM matches WHERE utc_date='2026-08-01T11:30:00Z'")
    assert len(hsv) == 1 and hsv[0]["id"] == fdc.match_id("D2", "2026-08-01", "Hamburg", "Hertha")
    # Fixture Download (Süper Lig): format i stadion gospodarza
    fd = [{"DateUtc": z(3).replace("T", " "), "HomeTeam": "Göztepe", "AwayTeam": "Hertha BSC",
           "HomeTeamScore": None, "AwayTeamScore": None, "RoundNumber": 14, "Location": "Gürsel Aksel Stadyumu"}]
    schedules.get_json = lambda url, **kw: fd
    r = schedules._fixturedownload("super-lig", 2026)[0]
    assert r["utc"] == z(3) and r["venue"] == "Gürsel Aksel Stadyumu" and r["hg"] is None
    assert schedules.match_names(["Çaykur Rizespor", "Istanbul Basaksehir", "Göztepe"],
                                 ["Rizespor", "Buyuksehyr", "Goztep"]) == {
        "Çaykur Rizespor": "Rizespor", "Istanbul Basaksehir": "Buyuksehyr", "Göztepe": "Goztep"}
    # „ł” nie znika przy dopasowaniu (Ekstraklasa z TheSportsDB vs nazwy z football-data.co.uk)
    assert schedules.match_names(["Wisła Kraków", "Wisła Płock", "Zagłębie Lubin", "Legia Warsaw"],
                                 ["Wisla", "Wisla Plock", "Zaglebie", "Legia"]) == {
        "Wisła Kraków": "Wisla", "Wisła Płock": "Wisla Plock", "Zagłębie Lubin": "Zaglebie", "Legia Warsaw": "Legia"}
    # TheSportsDB: kolejki wokół najbliższego meczu, wynik tylko po końcu meczu, przełożone pominięte
    calls = []

    def tsdb(url, params=None, **kw):
        calls.append((url.rsplit("/", 1)[-1], params.get("r")))
        if "eventsnextleague" in url:
            return {"events": [{"intRound": "17", "strSeason": "2026-2027"}]}
        return {"events": {16: [{"strTimestamp": "2026-11-30T18:00:00", "strHomeTeam": "Korona Kielce",
                                 "strAwayTeam": "Cracovia", "intHomeScore": "0", "intAwayScore": "1", "strStatus": "FT"}],
                           17: [{"strTimestamp": "2026-12-04T17:00:00", "strHomeTeam": "Wieczysta Kraków",
                                 "strAwayTeam": "Korona Kielce", "intHomeScore": "1", "intAwayScore": "0",
                                 "strStatus": "1H", "strVenue": "Stadion Miejski"},
                                {"strTimestamp": "2026-12-05T13:45:00", "strHomeTeam": "Cracovia",
                                 "strAwayTeam": "Widzew Łódź", "strPostponed": "yes"}]}.get(params["r"])}
    schedules.get_json = tsdb
    rows = schedules._thesportsdb(4422, 2026)
    assert [c[1] for c in calls] == [None, 16, 17, 18, 19, 20, 21]
    assert len(rows) == 2 and rows[0]["hg"] == 0 and rows[0]["ag"] == 1 and rows[0]["matchday"] == 16
    assert rows[1]["utc"] == "2026-12-04T17:00:00Z" and rows[1]["hg"] is None and rows[1]["venue"] == "Stadion Miejski"


def test_odds():
    """Kursy: zapis z CSV, dopasowanie drużyn football-data.org po wynikach, value i porównanie z rynkiem."""
    from datetime import timedelta
    from sportdata import odds, model as m_
    from sportdata.sources import football_data_csv as fdc
    con = db.connect(Path(tempfile.mkdtemp()) / "odds.db")
    fill(con)
    q = lambda sql, *a: con.execute(sql, a).fetchall()
    # plik sezonu z football-data.co.uk dla PL: te same mecze, inne nazwy drużyn, czas UK
    rows = q("SELECT * FROM matches WHERE competition='PL' AND status='FINISHED' ORDER BY utc_date")
    season = rows[-1]["season"]
    csv_name = lambda t: f"Klub {t * 7 % 1000}"
    lines = ["Div,Date,Time,HomeTeam,AwayTeam,FTHG,FTAG,PSH,PSD,PSA,MaxH,MaxD,MaxA,PSCH,PSCD,PSCA,"
             "P>2.5,P<2.5,Max>2.5,Max<2.5,PC>2.5,PC<2.5,AvgH,AvgD,AvgA"]
    for r in rows:
        if r["season"] != season:
            continue
        d = datetime.fromisoformat(r["utc_date"].replace("Z", "+00:00")).astimezone(fdc.UK)
        lines.append(f"E0,{d:%d/%m/%Y},{d:%H:%M},{csv_name(r['home_id'])},{csv_name(r['away_id'])},"
                     f"{r['home_goals']},{r['away_goals']},2.10,3.40,3.60,2.30,3.60,3.90,2.00,3.50,3.80,1.90,1.95,2.00,2.05,1.85,2.00,2.05,3.30,3.50")
    up = q("SELECT * FROM matches WHERE competition='PL' AND status='TIMED' ORDER BY utc_date")[0]
    d = datetime.fromisoformat(up["utc_date"].replace("Z", "+00:00")).astimezone(fdc.UK)
    # średni kurs gospodarza zawyżony celowo (2,20 przy Pinnacle 1,50) → typ value do zapisania
    fixtures = ("Div,Date,Time,HomeTeam,AwayTeam,PSH,PSD,PSA,MaxH,MaxD,MaxA,AvgH,AvgD,AvgA\n"
                f"E0,{d:%d/%m/%Y},{d:%H:%M},{csv_name(up['home_id'])},{csv_name(up['away_id'])},1.50,4.20,6.50,"
                "2.40,4.40,7.00,2.20,4.00,6.00\n")
    files = {f"mmz4281/{fdc._season_path(season)}/E0.csv": "\n".join(lines) + "\n", "fixtures.csv": fixtures}
    fdc._get = lambda path: files[path]
    out = fdc.fetch_odds(con, "PL", season)
    assert "niedopasowane" not in out, out
    alias = {r["name"]: r["team_id"] for r in q("SELECT * FROM team_alias WHERE competition='PL'")}
    assert alias and all(csv_name(t) == n for n, t in alias.items()), "błędne dopasowanie drużyn"
    assert fdc.fetch_fixture_odds(con, ["PL"]) == 1
    # liga z CSV z pełnym terminarzem z innego źródła: kursy z pliku najbliższej kolejki po id z CSV
    files["fixtures.csv"] += "D2,05/12/2026,12:30,Hamburg,Hertha,2.00,3.40,3.70\n"
    files["new_league_fixtures.csv"] = "Country,League,Date,Time,Home,Away,PSCH,PSCD,PSCA\nPoland,Ekstraklasa,05/12/2026,18:00,Legia,Rakow,1.9,3.5,4.0\n"
    assert fdc.fetch_fixture_odds(con, ["PL", "D2", "POL"]) == 3
    assert q("SELECT pre_h FROM odds WHERE competition='D2' AND home_id=?", fdc.team_id("de", "Hamburg"))[0][0] == 2.0
    assert q("SELECT pre_src FROM odds WHERE competition='POL'")[0][0] == "PS"
    book = odds.by_match(con)
    assert book[up["id"]]["pre"] == [1.5, 4.2, 6.5] and book[up["id"]]["closing"] is None
    done = [r for r in rows if r["season"] == season][0]
    assert {k: book[done["id"]][k] for k in ("pre", "closing", "best", "avg", "src")} == \
        {"pre": [2.1, 3.4, 3.6], "closing": [2.0, 3.5, 3.8], "best": [2.3, 3.6, 3.9], "avg": [2.05, 3.3, 3.5], "src": "PS"}
    assert book[up["id"]]["avg"] == [2.2, 4.0, 6.0]
    assert book[done["id"]]["ou_pre"] == [1.9, 1.95] and book[done["id"]]["ou_best"] == [2.0, 2.05]
    assert book[done["id"]]["ou_closing"] == [1.85, 2.0]
    # kolumny „zamknięcia” w terminarzu nowych lig to bieżące kursy
    assert odds.from_row({"PSCH": "2", "PSCD": "3", "PSCA": "4"}, False)[:2] == ([2.0, 3.0, 4.0], "PS")
    assert odds.from_row({"B365H": "2", "B365D": "", "B365A": "4"}, True) == (None,) * 6
    assert odds.ou_from_row({"Avg>2.5": "1.8", "Avg<2.5": "2.0"}) == ([1.8, 2.0], None, None)
    # stara baza z gałęzi "data" (bez nowych kolumn) dostaje je przy połączeniu
    old = Path(tempfile.mkdtemp()) / "old.db"
    import sqlite3
    c0 = sqlite3.connect(old)
    c0.execute("CREATE TABLE odds (competition TEXT, home_id INTEGER, away_id INTEGER, day TEXT, pre_h REAL, pre_d REAL,"
               " pre_a REAL, pre_src TEXT, cl_h REAL, cl_d REAL, cl_a REAL, cl_src TEXT, updated_at TEXT,"
               " PRIMARY KEY (competition, home_id, away_id, day))")
    c0.execute("CREATE TABLE predictions (match_id INTEGER PRIMARY KEY, p_home REAL, p_draw REAL, p_away REAL,"
               " exp_home REAL, exp_away REAL, p_over25 REAL, p_btts REAL, top_score TEXT, created_at TEXT)")
    c0.commit(); c0.close()
    c1 = db.connect(old)
    assert {"best_h", "best_a", "avg_h"} <= {r[1] for r in c1.execute("PRAGMA table_info(odds)")}
    assert "blend_w" in {r[1] for r in c1.execute("PRAGMA table_info(predictions)")}
    # łączenie z rynkiem: w=1 sam model, w=0 sam rynek; waga dobrana tak, by log-loss był najniższy
    assert m_.blend([0.5, 0.3, 0.2], [0.4, 0.3, 0.3], 1.0) == [0.5, 0.3, 0.2]
    assert all(abs(a - b) < 1e-9 for a, b in zip(m_.blend([0.5, 0.3, 0.2], [0.4, 0.3, 0.3], 0.0), [0.4, 0.3, 0.3]))
    assert m_.blend([0.5, 0.3, 0.2], None, 0.3) == [0.5, 0.3, 0.2]
    sharp = [([0.6, 0.2, 0.2], [0.2, 0.2, 0.6], 2)] * 20 + [([0.6, 0.2, 0.2], [0.2, 0.2, 0.6], 0)] * 5
    assert m_.fit_blend(sharp) < 0.5 and m_.fit_blend([(a, b, 0) for a, b, _ in sharp]) == 1.0
    # value i marża
    assert m_.value_bet([0.5, 0.3, 0.2], [2.4, 3.2, 4.0]) == (0, 0.19999999999999996)
    assert m_.value_bet([0.4, 0.3, 0.3], [2.4, 3.2, 3.0]) is None
    # value po podatku 12%: +10% przed podatkiem to po podatku strata, więc to już nie value
    assert m_.value_bet([0.5, 0.3, 0.2], [2.2, 3.2, 4.0], m_.VALUE_EDGE, m_.TAX) is None
    assert m_.value_bet([0.5, 0.3, 0.2], [2.4, 3.2, 4.0], m_.VALUE_EDGE, m_.TAX)[0] == 0   # 0,5 × 2,4 × 0,88 = 1,056
    from sportdata import value as value_mod, stats as stats_mod, journal as journal_mod
    assert value_mod.status([0.5, 0.3, 0.2], None) == {"bet": False, "why": "brak_kursow"}
    st_ = value_mod.status([0.5, 0.3, 0.2], [2.2, 3.2, 4.0])
    assert st_["why"] == "za_mala" and st_["i"] == 0 and abs(st_["ev"] - (0.5 * 2.2 * 0.88 - 1)) < 1e-4
    assert value_mod.status([0.5, 0.3, 0.2], [2.2, 3.2, 4.0], {"pick": 2, "ev": 0.05})["bet"]
    assert value_mod.status([0.5, 0.3, 0.2], [2.2, 3.2, 4.0], None, "avg") == {"bet": False, "why": "brak_pinnacle"}
    # korekta Bonferroniego w werdykcie dziennika: 3 sposoby → z ≈ 2,39
    assert abs(stats_mod.z_bonferroni(1) - 1.96) < 0.01 and abs(stats_mod.z_bonferroni(3) - 2.394) < 0.01
    r_ = journal_mod._report([0.0] * 500, [0.0] * 500, [0.14 + 0.5 * (-1) ** k for k in range(500)], 250)
    assert r_["clv_lo_adj"] < r_["clv_lo"]
    assert journal_mod.verdict({**r_, "clv_lo": 0.2}) == journal_mod.verdict(r_)   # werdykt bierze przedział skorygowany
    assert abs(sum(m_.market_probs([1.9, 3.5, 4.2])) - 1) < 1e-12
    # backtest z rynkiem i wynikami per liga; model ze wspólną μ/H nadal działa
    now = datetime.now(timezone.utc)
    played = run.finished_matches(con)
    assert any(p["odds"] for p in played) and all(p["comp"] for p in played)
    bt = m_.backtest(played, now, weeks=8)
    assert bt["market"]["n"] > 0 and bt["blend"]["n"] > 0 and set(bt["leagues"]) == {"PL", "BL1"}
    assert bt["ou"]["n"] > 0 and 0 <= bt["ou"]["w"] <= 1 and len(bt["ou"]["value"]) == len(m_.VALUE_EDGES)
    assert set(bt["trust"]) >= {"zgodne"} and all(t["n"] > 0 for t in bt["trust"].values())
    assert 0 <= bt["blend"]["w"] <= 1 and [v["edge"] for v in bt["blend"]["value"]] == list(m_.VALUE_EDGES)
    assert [v["edge"] for v in bt["blend"]["value_avg"]] == list(m_.VALUE_EDGES)
    assert any(p.get("odds_avg") for p in played)
    assert m_.backtest(played, now, weeks=8, league_prior=None)["n"] == bt["n"]
    mod = m_.PoissonModel().fit(played, now)
    assert set(mod.league) == {"PL", "BL1"} and mod.params("XYZ") == (mod.mu, mod.home_adv)
    assert mod.predict(100, 101, "PL") != mod.predict(100, 101, "BL1")
    run.predict_upcoming(con, mod, now, 0.3)
    pr = q("SELECT * FROM predictions WHERE match_id=?", up["id"])[0]
    assert pr["blend_w"] == 0.3 and pr["m_home"] != pr["p_home"]   # mecz z kursami: prognoza łączona
    assert q("SELECT COUNT(*) FROM predictions WHERE blend_w=1")[0][0] > 0     # bez kursów: sam model
    assert pr["mkt_src"] == "avg" and q("SELECT COUNT(*) FROM predictions WHERE blend_w=1 AND mkt_src IS NOT NULL")[0][0] == 0
    # świeży Pinnacle z PropLine (≤ 36 h) zastępuje średnią „pre” w prognozie łączonej; stary odczyt – nie
    from datetime import timedelta as td
    fair = [0.2, 0.3, 0.5]
    assert m_.market_for([2.2, 3.4, 3.1], {"fair": fair, "updated_at": now.isoformat()}, now) == (fair, "pinnacle")
    old_pl = {"fair": fair, "updated_at": (now - td(hours=40)).isoformat()}
    mk, src = m_.market_for([2.2, 3.4, 3.1], old_pl, now)
    assert src == "avg" and mk == m_.market_probs([2.2, 3.4, 3.1]) and m_.market_for(None, None, now) == (None, None)
    # od 2026.12.8: bez świeżego Pinnacle → świeże kursy polskich bukmacherów bez marży (przed średnią „pre”);
    # wiek Pinnacle liczony od fair_at (odczyt Pinnacle), nie od ostatniego odczytu kursów PL
    plf = [0.25, 0.3, 0.45]
    assert m_.market_for([2.2, 3.4, 3.1], {"plfair": plf, "updated_at": now.isoformat()}, now) == (plf, "pl")
    stale_pin = {"fair": fair, "fair_at": (now - td(hours=40)).isoformat(), "plfair": plf, "updated_at": now.isoformat()}
    assert m_.market_for([2.2, 3.4, 3.1], stale_pin, now) == (plf, "pl")
    assert m_.market_for([2.2, 3.4, 3.1], {**stale_pin, "fair_at": now.isoformat()}, now) == (fair, "pinnacle")
    assert m_.market_for([2.2, 3.4, 3.1], {"plfair": plf, "updated_at": (now - td(hours=40)).isoformat()}, now)[1] == "avg"
    con.execute("""INSERT INTO pl_odds (match_id, first_seen, updated_at, kickoff, n_books, pl_h, pl_d, pl_a,
                       fair_h, fair_d, fair_a) VALUES (?,?,?,?,1,2,3,4,?,?,?)""",
                (up["id"], now.isoformat(), (now - td(hours=2)).isoformat(), up["utc_date"], *fair))
    run.predict_upcoming(con, mod, now, 0.3)
    pr2 = q("SELECT * FROM predictions WHERE match_id=?", up["id"])[0]
    assert pr2["mkt_src"] == "pinnacle" and pr2["odds_h"] == pr["odds_h"]   # kurs do CLV dalej średnia „pre”
    exp = m_.blend([pr2["m_home"], pr2["m_draw"], pr2["m_away"]], fair, 0.3)
    assert all(abs(a - b) < 1e-9 for a, b in zip(exp, [pr2["p_home"], pr2["p_draw"], pr2["p_away"]]))
    con.execute("UPDATE pl_odds SET updated_at=? WHERE match_id=?", ((now - td(hours=40)).isoformat(), up["id"]))
    run.predict_upcoming(con, mod, now, 0.3)
    assert q("SELECT mkt_src FROM predictions WHERE match_id=?", up["id"])[0][0] == "avg"
    # value od najlepszego ŚWIEŻEGO kursu polskiego bukmachera: stary odczyt PropLine (40 h) i sama średnia „pre” → brak typu
    from sportdata import dashboard, value
    assert value.track(con, now) == "0 nowych typów value"
    assert value.reference({"best": [2.2, 3, 4], "updated_at": (now - td(hours=40)).isoformat()}, now) == (None, None)
    con.execute("UPDATE pl_odds SET updated_at=?, pl_h=2.2, pl_d=3, pl_a=4, book_h='sts' WHERE match_id=?",
                ((now - td(hours=1)).isoformat(), up["id"]))
    from sportdata.sources import propline
    assert value.reference(propline.latest(con)[up["id"]], now)[0] == [2.2, 3, 4]
    # prognoza bez świeżego Pinnacle (mkt_src = avg) → brak value; z Pinnacle → typ zapisany przed meczem,
    # drugi przebieg go nie zmienia ani nie dubluje, nawet gdy kurs spadnie
    assert value.track(con, now) == "0 nowych typów value"
    con.execute("UPDATE predictions SET mkt_src='pinnacle' WHERE match_id=?", (up["id"],))
    assert value.track(con, now) == "1 nowych typów value"
    con.execute("UPDATE pl_odds SET pl_h=1.4 WHERE match_id=?", (up["id"],))
    assert value.track(con, now) == "0 nowych typów value"
    vb = q("SELECT * FROM value_bets")[0]
    assert vb["match_id"] == up["id"] and vb["pick"] == 0 and vb["odds"] == 2.2 and vb["book"] == "STS"
    con.execute("UPDATE pl_odds SET pl_h=2.2 WHERE match_id=?", (up["id"],))
    sm = value.summary(con)
    assert sm["pending"] == 1 and sm["n"] == 0
    dashboard.build(con, mod, bt, now, None, None, ["Krok „pogoda” nie udał się"])
    html = (ROOT / "docs" / "index.html").read_text(encoding="utf-8")
    assert '"odds":[1.5,4.2,6.5]' in html and '"value_edge"' in html and '"warnings":["Krok' in html
    assert '"value":{"i":0' in html and '"book":"STS"' in html
    assert '"bet":{"bet":true' in html and '"why":"brak_kursow"' in html and '"value_edge_gross"' in html
    con.execute("UPDATE matches SET status='FINISHED', home_goals=2, away_goals=0 WHERE id=?", (up["id"],))
    sm = value.summary(con)
    assert sm["n"] == 1 and sm["hits"] == 1 and abs(sm["profit"] - 1.2) < 1e-9 and abs(sm["profit_max"] - 1.2) < 1e-9
    con.execute("UPDATE matches SET status='TIMED', home_goals=NULL, away_goals=NULL WHERE id=?", (up["id"],))
    print("kursy:", out, "| łączenie:", {k: bt["blend"][k] for k in ("w", "n")}, bt["blend"]["value"][1])


def test_cups_and_health():
    """Liga Europy z OpenLigaDB (niemieckie nazwy → drużyny z lig krajowych) i codzienna kontrola lig."""
    from datetime import timedelta
    from sportdata import config, health
    from sportdata.sources import cups, football_data_csv as fdc
    now = datetime.now(timezone.utc)
    z = lambda d: (now + timedelta(days=d)).strftime("%Y-%m-%dT%H:00:00Z")
    con = db.connect(Path(tempfile.mkdtemp()) / "cups.db")
    for tid, name, short in [(1, "Juventus FC", "Juventus"), (2, "AC Milan", "Milan"), (3, "FC Internazionale Milano", "Inter"),
                             (4, "Sparta Rotterdam", "Sparta"), (5, "Olympique Lyonnais", "Olympique Lyon")]:
        con.execute("INSERT INTO teams (id, name, short_name) VALUES (?,?,?)", (tid, name, short))
        con.execute("INSERT INTO matches (id, competition, season, utc_date, status, home_id, away_id, home_goals, away_goals)"
                    " VALUES (?,?,?,?,?,?,?,?,?)", (tid, "SA", 2026, z(-30), "FINISHED", tid, 99, 1, 0))
    m = cups.map_teams(con, [("Juventus Turin", "Juventus"), ("AC Mailand", "AC Mailand"), ("Olympique Lyon", "Lyon"),
                             ("Inter Club d'Escaldes", "Inter Escaldes"), ("Sparta Prag", "Sparta"),
                             ("Celtic Glasgow", "Celtic")], now)
    assert m == {"Juventus Turin": 1, "AC Mailand": 2, "Olympique Lyon": 5, "Inter Club d'Escaldes": None,
                 "Sparta Prag": None, "Celtic Glasgow": None}, m
    olg = [
        {"matchID": 1, "matchDateTimeUTC": z(-7), "matchIsFinished": True, "group": {"groupOrderID": 4, "groupName": "4. Spieltag"},
         "team1": {"teamName": "Juventus Turin"}, "team2": {"teamName": "Celtic Glasgow"},
         "matchResults": [{"resultTypeID": 2, "pointsTeam1": 2, "pointsTeam2": 0}]},
        {"matchID": 2, "matchDateTimeUTC": z(2), "matchIsFinished": False, "group": {"groupOrderID": 5},
         "team1": {"teamName": "Celtic Glasgow"}, "team2": {"teamName": "AC Mailand"}, "matchResults": []},
    ]
    cups.get_json = lambda url, **kw: olg
    config.LEAGUES["EL"] = {"name": "Liga Europy", "country": None, "source": "openligadb", "openligadb": "uel{sezon}",
                            "puchar": True, "terminarz": None, "apifootball": None}
    assert cups.fetch_cup(con, "EL", 2026).startswith("2 meczów, 2/3")
    q = lambda sql, *a: con.execute(sql, a).fetchall()
    fin = q("SELECT * FROM matches WHERE competition='EL' AND status='FINISHED'")[0]
    assert fin["home_id"] == 1 and fin["away_id"] == fdc.team_id("uefa", "Celtic Glasgow") and fin["home_goals"] == 2
    assert q("SELECT * FROM matches WHERE competition='EL' AND status='TIMED'")[0]["away_id"] == 2
    cups.fetch_cup(con, "EL", 2026)                                  # drugi przebieg bez duplikatów
    assert len(q("SELECT * FROM matches WHERE competition='EL'")) == 2

    # kontrola: błąd pobierania, liga bez meczów, mecz bez wyniku długo po terminie
    con.execute("INSERT INTO matches (id, competition, season, utc_date, status, home_id, away_id) VALUES (?,?,?,?,?,?,?)",
                (77, "SA", 2026, z(-9), "TIMED", 1, 2))
    saved = dict(config.LEAGUES)
    config.LEAGUES.clear()
    config.LEAGUES.update({"SA": saved.get("SA") or {"name": "Serie A"}, "EL": saved["EL"],
                           "XX": {"name": "Pusta liga"}})
    health.LEAGUES = config.LEAGUES
    try:
        pr, wr = health.check(con, ["EL: sezon (OpenLigaDB)", "pogoda", "PL: kursy (football-data.co.uk)"], now, 2026)
    finally:
        config.LEAGUES.clear(); config.LEAGUES.update(saved)
    assert any("Serie A" in p and "bez wyniku" in p and "(1)" in p for p in pr), pr
    assert any("Liga Europy" in p and "nie udało się" in p for p in pr), pr
    assert any("Pusta liga" in p and "brak meczów" in p for p in pr), pr
    assert len(pr) == 3 and not any("pogoda" in p for p in pr), pr   # pogoda i kursy = tylko ostrzeżenia
    assert len(wr) == 2 and any("pogoda" in w for w in wr) and any("kursy" in w for w in wr), wr
    health.PROBLEMS_FILE = Path(tempfile.mkdtemp()) / "problems.txt"
    health.report(pr, wr)
    assert health.PROBLEMS_FILE.read_text(encoding="utf-8").count("\n") == 3
    health.report([])
    assert health.PROBLEMS_FILE.read_text(encoding="utf-8") == ""


def test_coupon():
    """Kupon dnia: wybór typów, zapis raz dziennie, rozliczenie, backtest i zakładka w aplikacji."""
    from datetime import timedelta
    from sportdata import coupon, odds, dashboard
    con = db.connect(Path(tempfile.mkdtemp()) / "coupon.db")
    fill(con)
    now = datetime.now(timezone.utc)
    played = run.finished_matches(con)
    mod = mdl.PoissonModel().fit(played, now)
    # pierwsze nadchodzące mecze od jutra: kursy zgodne z modelem (bez ostrzeżeń); jeden z kursem za niskim.
    # Bez meczów o 0:00–0:59 czasu polskiego: kupon powstaje o 0:30, więc nie mają prognozy. Dane testowe zależą od godziny
    # uruchomienia, przez co test padał ok. 10:00–10:59 UTC i blokował szybki przebieg (21–27.12.2026)
    start = coupon.pl_day(now + timedelta(days=1))
    kick = lambda r: datetime.fromisoformat(r["utc_date"].replace("Z", "+00:00")).astimezone(coupon.PL_TZ)
    ups = [r for r in con.execute("SELECT * FROM matches WHERE status='TIMED' ORDER BY utc_date")
           if coupon.pl_day(kick(r)) >= start and kick(r).hour >= 1][:6]
    assert len(ups) == 6
    # kupon tworzony o 0:30 czasu polskiego w dniu pierwszego meczu (bierze tylko mecze tego dnia)
    first = datetime.fromisoformat(ups[0]["utc_date"].replace("Z", "+00:00"))
    # w UTC, jak w produkcji: config.iso nie przelicza strefy, a mecze o 0:00 UTC (1:00 w Polsce) wypadałyby z prognoz
    when = (datetime.fromisoformat(coupon.pl_day(first)).replace(tzinfo=coupon.PL_TZ) + timedelta(minutes=30)).astimezone(timezone.utc)
    day_ids = {r["id"] for r in ups if coupon.pl_day(datetime.fromisoformat(r["utc_date"].replace("Z", "+00:00"))) == coupon.pl_day(when)}
    assert day_ids and all(coupon.pl_day(datetime.fromisoformat(r["utc_date"].replace("Z", "+00:00"))) >= coupon.pl_day(when) for r in ups)
    for i, r in enumerate(ups):
        p = mod.predict(r["home_id"], r["away_id"], r["competition"])
        q = [p["p_home"], p["p_draw"], p["p_away"]]
        o = [round(0.95 / x, 2) for x in q]
        con.execute("INSERT INTO odds (competition, home_id, away_id, day, pre_h, pre_d, pre_a, pre_src,"
                    " ou_pre_o, ou_pre_u) VALUES (?,?,?,?,?,?,?,?,?,?)",
                    (r["competition"], r["home_id"], r["away_id"], r["utc_date"][:10], *o, "PS",
                     round(0.95 / p["p_over25"], 2), round(0.95 / (1 - p["p_over25"]), 2)))
        # świeży kurs polskiego bukmachera (PropLine) – od 2026.12.5 kupon bierze kurs tylko stąd; bez kursu Fortuny na ostatni mecz
        con.execute("""INSERT INTO pl_odds (match_id, first_seen, updated_at, kickoff, n_books, pl_h, pl_d, pl_a,
                           book_h, book_d, book_a) VALUES (?,?,?,?,1,?,?,?,'sts','fortuna_pl','sts')""",
                    (r["id"], (when - timedelta(hours=1)).isoformat(), (when - timedelta(hours=1)).isoformat(), r["utc_date"], *o))
        # ostatni mecz celowo daleko od rynku → ostrzeżenie, nie może trafić na kupon
        if i == 5:
            con.execute("UPDATE odds SET pre_h=?, pre_d=?, pre_a=? WHERE home_id=? AND away_id=?",
                        (*[round(0.95 / x, 2) for x in (q[2], q[1], q[0])], r["home_id"], r["away_id"]))
    con.commit()
    run.predict_upcoming(con, mod, when, 0.05)
    book = odds.by_match(con)
    assert coupon.best_pick([("1X2", 0, 0.7, 1.15), ("1X2", 1, 0.2, 5), ("1X2", 2, 0.1, 9)]) is None   # kurs za niski
    # wszystkie rynki: z typów p ≥ 55% i kurs ≥ 1,25 wygrywa najlepszy iloczyn szansa × kurs
    assert coupon.best_pick([("1X2", 0, 0.5, 1.9), ("G", 0, 0.6, 1.6, 2.5), ("DC", 0, 0.8, 1.25), ("BTTS", 0, 0.6, 1.7)])[:2] == ("BTTS", 0)
    # kupon z jednego typu: tylko od SINGLE_FROM_HOUR (rano czekamy, czy dojdą kolejne mecze), 0 typów = brak
    one = [(1, ("1X2", 0, 0.6, 1.6))]
    assert coupon.choose(one) == one and coupon.choose(one, single=False) == [] and coupon.choose([]) == []
    assert len(coupon.choose(one + [(2, ("1X2", 2, 0.7, 1.4))], single=False)) == 2
    out = coupon.make_today(con, mod, when, book, 0.1)
    legs = con.execute("SELECT * FROM coupon_legs").fetchall()
    c = con.execute("SELECT * FROM coupons").fetchone()
    print("kupon:", out, [(l["market"], l["pick"], round(l["prob"], 2), l["odds"]) for l in legs])
    if c["status"] == "none":   # dane syntetyczne bez wyraźnych faworytów – zasady wyboru sprawdzone wyżej
        assert not legs
    else:
        assert c["status"] == "pending" and 1 <= len(legs) <= coupon.LEGS
        assert ups[5]["id"] not in {l["match_id"] for l in legs}
        assert {l["match_id"] for l in legs} <= day_ids                      # tylko mecze dnia kuponu
        assert all(l["book"] in ("STS", "Fortuna") for l in legs)
        assert all(l["prob"] >= coupon.MIN_PROB and l["odds"] >= coupon.MIN_ODDS for l in legs)
        assert abs(c["prob"] - __import__("math").prod(l["prob"] for l in legs)) < 1e-9
        # drugi przebieg tego samego dnia nie zmienia kuponu
        assert "już jest" in coupon.make_today(con, mod, when + timedelta(hours=2), book, 0.1)
        # rozliczenie: wszystkie typy trafione → wygrany; potem jeden przegrany → przegrany
        for l in legs:
            hg, ag = {("1X2", 0): (2, 0), ("1X2", 1): (1, 1), ("1X2", 2): (0, 2),
                      ("OU", 0): (2, 1), ("OU", 1): (1, 0)}[(l["market"], l["pick"])]
            con.execute("UPDATE matches SET status='FINISHED', home_goals=?, away_goals=? WHERE id=?", (hg, ag, l["match_id"]))
        assert coupon.settle(con, when + timedelta(days=1)) == 1
        assert con.execute("SELECT status FROM coupons").fetchone()[0] == "won"
        s = coupon.summary(con)
        assert s["stats"]["n"] == 1 and s["stats"]["won"] == 1 and abs(s["stats"]["profit"] - (c["odds"] - 1)) < 1e-9
    assert coupon.leg_won("OU", 1, 1, 1) and not coupon.leg_won("OU", 0, 1, 1) and coupon.leg_won("1X2", 1, 2, 2)
    assert coupon.leg_won("DC", 0, 1, 1) and not coupon.leg_won("DC", 0, 0, 1) and coupon.leg_won("DC", 1, 0, 1)
    assert coupon.leg_won("BTTS", 0, 1, 2) and coupon.leg_won("BTTS", 1, 0, 2) and not coupon.leg_won("BTTS", 1, 1, 1)
    assert coupon.leg_won("G", 0, 2, 2, 3.5) and coupon.leg_won("G", 1, 0, 1, 1.5) and coupon.leg_won("G", 0, 1, 1, 2.0) is None
    assert coupon.leg_won("SM:rozne", 0, 1, 1, 9.5, {"rozne": 11}) and coupon.leg_won("SM:rozne", 0, 1, 1, 9.5, None) is None
    assert coupon.label("G", 1, 3.5) == "Under 3,5 goli" and coupon.label("DC", 2) == "X2 (podwójna szansa)"
    # typy z rynków dodatkowych (pl_props): BTTS ze świeżym kursem PL, rożne bez kursu PL (tylko Pinnacle) odpadają
    r0 = con.execute("SELECT p.* FROM predictions p WHERE match_id=?", (ups[0]["id"],)).fetchone()
    stamp = (when - timedelta(hours=1)).isoformat(timespec="seconds")
    pb = r0["p_btts"]
    for side, pp in ((0, pb), (1, 1 - pb)):
        con.execute("INSERT OR REPLACE INTO pl_props VALUES (?, 'btts', 0, ?, ?, ?, 'sts', NULL, NULL, ?)",
                    (ups[0]["id"], side, stamp, round(0.97 / pp, 2), pp))
        con.execute("INSERT OR REPLACE INTO pl_props VALUES (?, 'rozne', 9.5, ?, ?, NULL, NULL, NULL, 1.9, 0.5)",
                    (ups[0]["id"], side, stamp))
    opts = coupon.options(con, r0, None, None, when)
    assert {o[0] for o in opts} == {"BTTS"} and all(o[5] == "STS" for o in opts)
    # mecz przełożony: typ zwrócony, kupon liczony bez niego
    assert coupon.payout([{"result": "void", "odds": 3.0}, {"result": "won", "odds": 1.5}]) == 1.5
    con.execute("INSERT INTO coupons VALUES ('2000-01-01', '2000-01-01', 'pending', 2.0, 0.4, NULL)")
    con.execute("INSERT INTO coupon_legs (day, match_id, market, pick, odds, prob, result) VALUES ('2000-01-01', -5, '1X2', 0, 2.0, 0.4, 'pending')")
    coupon.settle(con, now)
    assert con.execute("SELECT status FROM coupons WHERE day='2000-01-01'").fetchone()[0] == "void"
    # mecz chwilowo zniknął z bazy albo jest przełożony: bez zwrotu przed upływem VOID_DAYS (błąd z 19.12 i 21.12.2026)
    mid = played[0]["id"]
    hg, ag = played[0]["hg"], played[0]["ag"]
    lose = 0 if hg < ag else 2   # typ, który przegrał
    today = (now + timedelta(days=5)).date().isoformat()   # dzień bez innego kuponu w danych testowych
    con.execute("INSERT INTO coupons VALUES (?, ?, 'pending', 2.0, 0.4, NULL)", (today, today))
    con.execute("INSERT INTO coupon_legs (day, match_id, market, pick, odds, prob, result) VALUES (?, -6, '1X2', 0, 2.0, 0.4, 'pending')", (today,))
    con.execute("INSERT INTO coupon_legs (day, match_id, market, pick, odds, prob, result) VALUES (?, ?, '1X2', ?, 1.5, 0.6, 'void')", (today, mid, lose))
    coupon.settle(con, now)
    assert con.execute("SELECT result FROM coupon_legs WHERE day=? AND match_id=-6", (today,)).fetchone()[0] == "pending"
    # zwrócony typ, którego mecz ma już wynik, jest rozliczany ponownie, a kupon liczony od nowa
    assert con.execute("SELECT result FROM coupon_legs WHERE day=? AND match_id=?", (today, mid)).fetchone()[0] == "lost"
    assert con.execute("SELECT status FROM coupons WHERE day=?", (today,)).fetchone()[0] == "lost"
    con.execute("DELETE FROM coupon_legs WHERE day=?", (today,))
    con.execute("DELETE FROM coupons WHERE day=?", (today,))
    bt = coupon.backtest(played, now, 52)
    assert bt["days"] >= 0 and "n" in bt
    dashboard.build(con, mod, None, now, None, bt)
    html = (ROOT / "docs" / "index.html").read_text(encoding="utf-8")
    assert '"coupon":{"coupons":[' in html and '"Kupon"' in html


def test_stats_clv_versions():
    """Przedziały ufności, drawdown, CLV i wersje modelu: historia prognoz bez nadpisywania."""
    from datetime import timedelta
    from sportdata import stats, clv, model as mdl_
    assert stats.max_drawdown([1, -1, -1, 2, -3, 1]) == 3
    b = stats.bets([1.0, -1, -1, 0.5])
    assert b["n"] == 4 and abs(b["profit"] + 0.5) < 1e-9 and b["roi_lo"] < b["roi"] < b["roi_hi"] and b["lose_streak"] == 2
    w = stats.wilson(55, 100)
    assert 0.45 < w["lo"] < 0.55 < w["hi"] < 0.65
    # wzięty 2,20, zamknięcie 2,00/3,40/3,80 → p zamknięcia gospodarza ≈ 0,477 → CLV ≈ +5%
    c = clv.clv(2.20, [2.0, 3.4, 3.8], 0)
    assert 0.04 < c < 0.06, c
    assert clv.move([2.2, 3.4, 3.4], [2.0, 3.6, 3.8], 0) > 0       # rynek poszedł za gospodarzem
    assert clv.lean([0.5, 0.25, 0.25], [0.44, 0.28, 0.28], 0.05) == 0 and clv.lean([0.45, 0.28, 0.27], [0.44, 0.28, 0.28], 0.05) is None
    rows = [("2026-01-01", "PL", [0.55, 0.25, 0.2], [0.45, 0.28, 0.27], [2.1, 3.4, 3.5], [1.9, 3.6, 4.0], 0)] * 5
    rep = clv.backtest_report(rows)
    assert rep["lean"][1]["n"] == 5 and rep["lean"][1]["move"] > 0 and rep["all_sides"]["n"] == 15

    ver = mdl_.version()
    assert ver.startswith(mdl_.MODEL_VERSION + "+")
    con = db.connect(Path(os.environ["SPORTDATA_DB"]))
    played = run.finished_matches(con)
    now = datetime.now(timezone.utc)
    m = mdl_.PoissonModel().fit(played, now)
    run.predict_upcoming(con, m, now)
    n1 = con.execute("SELECT COUNT(*) FROM prediction_log").fetchone()[0]
    run.predict_upcoming(con, m, now + timedelta(minutes=1))   # te same liczby → nic nowego w historii
    assert con.execute("SELECT COUNT(*) FROM prediction_log").fetchone()[0] == n1
    assert con.execute("SELECT COUNT(*) FROM predictions WHERE model_version=?", (ver,)).fetchone()[0] > 0
    orig = mdl_.version
    mdl_.version = lambda: "test+0000000"   # nowa wersja modelu → nowe wpisy, stare zostają
    try:
        run.predict_upcoming(con, m, now + timedelta(minutes=2))
    finally:
        mdl_.version = orig
    vers = {r[0] for r in con.execute("SELECT DISTINCT model_version FROM prediction_log")}
    assert {ver, "test+0000000"} <= vers, vers
    assert con.execute("SELECT COUNT(*) FROM prediction_log").fetchone()[0] >= 2 * n1
    assert con.execute("SELECT COUNT(*) FROM model_versions").fetchone()[0] >= 2
    live = clv.live(con)
    assert set(live) >= {"value", "coupon", "lean", "waiting"}


def test_journal():
    from sportdata import journal as j
    p = j.corrected([2.0, 3.4, 4.0], "PL")
    assert abs(sum(p) - 1) < 1e-12 and j.corrected(None, "PL") is None
    assert abs(j.net(2.0) - 1.76) < 1e-12
    # najlepszy kurs wyraźnie ponad rynkiem → typ „shop”; kurs ≥ MAX_ODDS nie jest typowany
    o = {"pre": [2.0, 3.4, 4.0], "avg": [2.0, 3.4, 4.0], "best": [2.3, 3.5, 4.1], "src": "Avg"}
    pk = j.picks(o, "PL")
    assert pk["shop"][0] == 0 and pk["shop"][2] == 2.3 and pk["shop"][3] >= j.EDGE
    assert j.picks({"pre": [1.3, 5.5, 9.0], "best": [1.31, 5.6, 12.0]}, "PL").get("shop", (None,))[0] != 2
    assert j.picks({"pre": [2.0, 3.4, 4.0]}, "PL") == {}
    # rozliczenie: wygrana po podatku = 0,88 × kurs − 1
    g, nt, clv, won = j._settle(0, 2.3, 2, 1, [2.1, 3.4, 3.8])
    assert won and abs(g - 1.3) < 1e-12 and abs(nt - (2.3 * 0.88 - 1)) < 1e-12 and clv is not None
    assert j._settle(0, 2.3, 0, 1, None)[:3] == (-1.0, -1.0, None)
    r = j._report([1.3, -1.0], [1.024, -1.0], [0.05, 0.01], 1)
    assert r["n"] == 2 and j.verdict(r) == "wait"
    print("✓ dziennik wirtualny")


def test_propline():
    """Kursy PL/Pinnacle z PropLine (bez internetu: podmieniona funkcja pobierania) i typ „pl” w dzienniku."""
    from datetime import timedelta
    from sportdata import journal as j, config
    from sportdata.config import iso
    from sportdata.sources import propline as pr
    assert pr.decimal(-200) == 1.5 and pr.decimal(150) == 2.5 and pr.decimal(2.1) == 2.1 and pr.decimal(1.0) is None
    con = db.connect(Path(tempfile.mkdtemp()) / "pl.db")
    now = datetime(2026, 12, 1, 12, tzinfo=timezone.utc)
    kick = now + timedelta(days=1)
    con.executemany("INSERT INTO teams (id, name, short_name) VALUES (?,?,?)",
                    [(1, "Manchester United FC", "Man United"), (2, "Arsenal FC", "Arsenal"), (3, "Chelsea FC", "Chelsea")])
    con.execute("INSERT INTO matches (id, competition, utc_date, status, home_id, away_id) VALUES (10,'PL',?,'TIMED',1,2)",
                (iso(kick),))
    con.execute("INSERT INTO matches (id, competition, utc_date, status, home_id, away_id) VALUES (11,'PL',?,'TIMED',3,1)",
                (iso(kick + timedelta(days=3)),))
    h2h = lambda home, away, o: {"key": "h2h", "outcomes": [{"name": home, "price": o[0]}, {"name": "Draw", "price": o[1]},
                                                             {"name": away, "price": o[2]}]}
    ev = lambda home, away, t, books: {"home_team": home, "away_team": away, "commence_time": iso(t),
                                       "bookmakers": [{"key": k, "markets": [h2h(home, away, o)]} for k, o in books.items()]}
    events = [ev("Manchester United", "Arsenal", kick + timedelta(minutes=30),
                 {"pinnacle": [2.50, 3.40, 2.90], "sts": [2.70, 3.20, 2.70], "fortuna_pl": [2.55, 3.30, 2.80]}),
              ev("Chelsea", "Manchester United", kick + timedelta(days=3),
                 {"pinnacle": [1.90, 3.60, 4.20], "sts": [1.85, 3.40, 4.00]}),
              ev("Liverpool", "Everton", kick, {"pinnacle": [1.5, 4.5, 7.0], "sts": [1.5, 4.2, 6.5]}),   # brak w bazie
              ev("Arsenal", "Chelsea", now - timedelta(hours=1), {"sts": [2, 3, 4]})]                    # już trwa
    calls = []

    def fake(url, params):
        calls.append(url)
        if url.endswith("/soccer_epl/odds"):
            return events
        if url.endswith("/soccer_poland_ekstraklasa/odds") or url.endswith("/soccer_ekstraklasa/odds") \
                or url.endswith("/soccer_efl_champ/odds"):
            raise RuntimeError("404")
        return []
    msg = pr.fetch(con, now, fake)
    assert "2 meczów" in msg and "1 niedopasowanych" in msg and "POL" in msg, msg
    assert "Liverpool – Everton" in msg, msg   # nazwy niedopasowanych w logu (do ALIASES)
    # Championship: alias The Odds API nie działa w PropLine → zapasowy klucz z ALT_SPORTS
    assert any(u.endswith("/soccer_efl_champ/odds") for u in calls) and any(u.endswith("/soccer_championship/odds") for u in calls)
    lat = pr.latest(con)
    assert set(lat) == {10, 11} and lat[10]["best"] == [2.70, 3.30, 2.80] and lat[10]["book"] == ["sts", "fortuna_pl", "fortuna_pl"]
    assert abs(sum(lat[10]["fair"]) - 1) < 1e-9 and lat[10]["n_books"] == 2
    assert lat[10]["sts"] == [2.70, 3.20, 2.70] and lat[11]["sts"] == [1.85, 3.40, 4.00]   # kurs STS osobno (Mój kupon)
    assert lat[10]["fortuna"] == [2.55, 3.30, 2.80] and lat[11]["fortuna"] is None   # Fortuna osobno (Kursy PL vs uczciwe)
    from sportdata import dashboard as dsh
    ff = dsh.fresh_fair(lat[10], now)
    assert ff and abs(sum(ff) - 1) < 1e-9 and dsh.fresh_fair(lat[10], now + timedelta(hours=40)) is None
    # uczciwe szanse z kursów PL (średnia szans bez marży STS i Fortuny) i chwila odczytu Pinnacle
    exp = [sum(x) / 2 for x in zip(mdl.market_probs([2.70, 3.20, 2.70]), mdl.market_probs([2.55, 3.30, 2.80]))]
    assert all(abs(a - b / sum(exp)) < 1e-9 for a, b in zip(lat[10]["plfair"], exp))
    assert lat[10]["fair_at"] == lat[10]["updated_at"] == now.isoformat(timespec="seconds")
    assert pr.consensus([]) is None and pr.consensus([[2, 3, 4]]) == mdl.market_probs([2, 3, 4])
    # dopasowanie nazw: krótkie nazwy jako osobne słowo, wyjątki z ALIASES; bez fałszywych trafień
    assert pr._same("PSV Eindhoven", ("PSV", "PSV")) and pr._same("AZ Alkmaar", ("AZ", "AZ"))
    assert pr._same("NEC Nijmegen", ("NEC", "NEC")) and pr._same("Rennes", ("Stade Rennais FC 1901", "Stade Rennais"))
    assert pr._same("Pafos", ("Paphos FC", "Paphos FC")) and not pr._same("Arsenal", ("AZ", "AZ"))
    assert not pr._same("Lazio", ("AS Roma", "Roma"))
    # wyjątki z logu przebiegu 9.12.2026 (puchary, Hiszpania, Holandia, Championship, Süper Lig)
    for ext, ours in (("Bilbao", ("Athletic Club", "Athletic")), ("Nijmegen", ("NEC", "NEC")),
                      ("Wolves", ("Wolverhampton Wanderers FC", "Wolverhampton")), ("OFI Crete", ("OFI Kreta", "OFI Kreta")),
                      ("Amed Sportif Faaliyetler", ("Amedspor", "Amedspor")), ("Erzurum BB", ("Erzurumspor", "Erzurumspor")),
                      ("Istanbul Basaksehir", ("Buyuksehyr", "Buyuksehyr")),
                      ("1. FC Cologne", ("1. FC Köln", "1. FC Köln")), ("St. Truidense VV", ("VV Sint-Truiden", "Sint-Truiden"))):
        assert pr._same(ext, ours), ext
    assert not pr._same("Wolves", ("Millwall FC", "Millwall")) and not pr._same("Bilbao", ("Rayo Vallecano de Madrid", "Rayo"))
    # brak klucza i brak podmiany = krok pomijany; wszystkie ligi z błędem = wyjątek (żółte ostrzeżenie)
    assert "pomijam" in pr.fetch(con, now) if not config.PROPLINE_API_KEY else True
    try:
        pr.fetch(con, now, lambda u, p: (_ for _ in ()).throw(RuntimeError("401")))
        assert False
    except RuntimeError as e:
        assert "żadnej ligi" in str(e)
    # typ „pl”: 1 u STS 2,70 vs uczciwe ~0,39 → przewaga ≥ 2%; mecz 11 bez przewagi
    pk = j.pick_pl(lat[10])
    assert pk and pk[0] == 0 and pk[2] == 2.70 and pk[4] == "sts" and j.pick_pl(lat[11]) is None
    assert j.pick_pl({**lat[10], "fair_at": "2026-11-30T00:00:00+00:00"}) is None   # Pinnacle z innego odczytu
    assert "1 nowych" in j.track(con, now)
    row = con.execute("SELECT * FROM journal WHERE strategy='pl'").fetchone()
    assert row["match_id"] == 10 and row["src"] == "sts"
    # później Pinnacle skraca kurs gospodarzy → CLV dodatnie; mecz rozegrany 2:1
    events[0]["bookmakers"][0]["markets"][0]["outcomes"][0]["price"] = 2.30
    pr.fetch(con, now + timedelta(hours=12), fake)
    con.execute("UPDATE matches SET status='FINISHED', home_goals=2, away_goals=1 WHERE id=10")
    sm = j.summary(con)
    r = sm["by"]["pl"]
    assert r["n"] == 1 and r["hits"] == 1 and abs(r["net"]["profit"] - (2.70 * 0.88 - 1)) < 1e-9 and r["clv"] > 0.1
    assert sm["pl_scan"]["n"] == 2 and 0 <= sm["pl_scan"]["net_pos"] <= sm["pl_scan"]["gross_pos"] <= 1
    assert sm["recent"][0]["s"] == "pl" or any(x["book"] == "sts" for x in sm["recent"])
    print("✓ PropLine: kursy polskich bukmacherów i typ „pl”")


def test_oddsapi():
    """Kursy pucharów z The Odds API (bez internetu): Pinnacle → fair_*, bez Pinnacle → średnia w plf_*; oszczędzanie kredytów."""
    from datetime import timedelta
    from sportdata import model as m_
    from sportdata.config import iso
    from sportdata.sources import oddsapi as oa, propline as pr
    con = db.connect(Path(tempfile.mkdtemp()) / "oa.db")
    now = datetime(2026, 12, 15, 12, tzinfo=timezone.utc)
    kick = now + timedelta(days=2)
    con.executemany("INSERT INTO teams (id, name, short_name) VALUES (?,?,?)",
                    [(1, "Riga FC", "Riga"), (2, "Atalanta BC", "Atalanta"), (3, "AFC Ajax", "Ajax"), (4, "Celtic FC", "Celtic")])
    con.execute("INSERT INTO matches (id, competition, utc_date, status, home_id, away_id) VALUES (20,'ECL',?,'TIMED',1,2)", (iso(kick),))
    con.execute("INSERT INTO matches (id, competition, utc_date, status, home_id, away_id) VALUES (21,'ECL',?,'TIMED',3,4)", (iso(kick),))
    h2h = lambda home, away, o: {"key": "h2h", "outcomes": [{"name": home, "price": o[0]}, {"name": "Draw", "price": o[1]},
                                                             {"name": away, "price": o[2]}]}
    ev = lambda home, away, books: {"home_team": home, "away_team": away, "commence_time": iso(kick),
                                    "bookmakers": [{"key": k, "markets": [h2h(home, away, o)]} for k, o in books.items()]}
    calls = []

    def fake(url, params):
        calls.append(url)
        assert params["regions"] == "eu" and params["markets"] == "h2h"
        if url.endswith("/soccer_uefa_europa_conference_league/odds"):
            return [ev("Riga FC", "Atalanta BC", {"pinnacle": [7.5, 5.0, 1.40], "unibet_eu": [7.0, 4.8, 1.38]}),
                    ev("Ajax", "Celtic", {"unibet_eu": [1.9, 3.6, 3.9], "betsson": [1.95, 3.5, 3.8]})], 480
        return [], 479
    msg = oa.fetch(con, now, fake)
    assert len(calls) == 1 and "Pinnacle w 1" in msg and "średnia bukmacherów w 1" in msg and "480" in msg, msg
    lat = pr.latest(con)
    assert abs(sum(lat[20]["fair"]) - 1) < 1e-9 and lat[20]["fair"][2] > 0.6 and lat[20]["best"] is None
    assert lat[21]["fair"] is None and lat[21]["plfair"] and abs(sum(lat[21]["plfair"]) - 1) < 1e-9
    mk, src = m_.market_for(None, lat[20], now)
    assert src == "pinnacle" and mk[2] > 0.6
    assert m_.market_for(None, lat[21], now)[1] == "pl"
    # świeży Pinnacle przy obu meczach → bez zapytań (kredyty)
    con.execute("UPDATE pl_odds SET fair_h=0.2, fair_d=0.3, fair_a=0.5, fair_at=? WHERE match_id=21", (now.isoformat(),))
    calls.clear()
    assert "pominięte" in oa.fetch(con, now, fake) and not calls
    # brak klucza i brak podmiany = krok pomijany
    from sportdata import config
    assert "pomijam" in oa.fetch(con, now) if not config.ODDS_API_KEY else True
    print("✓ The Odds API: kursy pucharów (Pinnacle albo średnia bukmacherów)")


def test_propline_rynki():
    """Rynki dodatkowe z PropLine (gole O/U, BTTS, podwójna szansa, rożne, kartki): parsowanie, Pinnacle bez marży,
    pominięcie nieznanego klucza rynku (HTTP 400) i dane dla aplikacji."""
    from datetime import timedelta
    from sportdata.config import iso
    from sportdata.sources import propline as pr, propline_rynki as px
    con = db.connect(Path(tempfile.mkdtemp()) / "px.db")
    now = datetime(2026, 12, 5, 12, tzinfo=timezone.utc)
    con.executemany("INSERT INTO teams (id, name, short_name) VALUES (?,?,?)", [(1, "Arsenal FC", "Arsenal"), (2, "Chelsea FC", "Chelsea")])
    for mid, dt in ((10, now + timedelta(hours=20)), (11, now + timedelta(days=5))):   # drugi mecz poza oknem 60 h
        con.execute("INSERT INTO matches (id, competition, utc_date, status, home_id, away_id) VALUES (?,'PL',?,'TIMED',1,2)", (mid, iso(dt)))
    # propline.fetch zapisuje id wydarzenia
    h2h = {"key": "h2h", "outcomes": [{"name": "Arsenal", "price": 2.0}, {"name": "Draw", "price": 3.5}, {"name": "Chelsea", "price": 4.0}]}
    evs = [{"id": "ev10", "home_team": "Arsenal", "away_team": "Chelsea", "commence_time": iso(now + timedelta(hours=20)),
            "bookmakers": [{"key": "pinnacle", "markets": [h2h]}, {"key": "sts", "markets": [h2h]}]},
           {"id": "ev11", "home_team": "Arsenal", "away_team": "Chelsea", "commence_time": iso(now + timedelta(days=5)),
            "bookmakers": [{"key": "pinnacle", "markets": [h2h]}]}]
    pr.fetch(con, now, lambda u, p: evs if u.endswith("/soccer_epl/odds") else [])
    assert con.execute("SELECT event_id, sport FROM pl_odds WHERE match_id=10").fetchone()[:] == ("ev10", "soccer_epl")
    ou = lambda key, pts: {"key": key, "outcomes": [o for pt, a, b in pts for o in ({"name": "Over", "price": a, "point": pt},
                                                                                     {"name": "Under", "price": b, "point": pt})]}
    event = {"id": "ev10", "home_team": "Arsenal", "away_team": "Chelsea", "bookmakers": [
        {"key": "pinnacle", "markets": [ou("totals", [(2.5, 1.95, 1.95), (3.5, 3.0, 1.40), (4.5, 6.0, 1.13)]), ou("total_corners", [(9.5, 1.90, 1.90), (10.0, 2.1, 1.75)]),
                                         ou("total_cards", [(4.5, 2.0, 1.8)]),
                                         {"key": "both_teams_to_score", "outcomes": [{"name": "Yes", "price": 1.80}, {"name": "No", "price": 2.05}]}]},
        {"key": "sts", "markets": [ou("totals", [(2.5, 1.90, 1.85)]),
                                   {"key": "double_chance", "outcomes": [{"name": "Arsenal or Draw", "price": 1.30}, {"name": "Arsenal or Chelsea", "price": 1.35},
                                                                         {"name": "Draw or Chelsea", "price": 1.95}]}]},
        {"key": "fortuna_pl", "markets": [ou("totals", [(2.5, 1.97, 1.80), (0.5, 1.41, 20.0)])]},   # 0,5: para niemożliwa → odpada
        {"key": "lvbet", "markets": [ou("totals", [(2.5, 1.92, 1.86), (4.5, 1.50, 2.50)])]},          # 4,5: niezgodne z Pinnacle → obaj odpadają
        {"key": "superbet_pl", "markets": [ou("totals", [(1.5, 1.30, 3.40), (1.5, 2.10, 1.70), (2.5, 3.30, 1.30)]),   # 2,5: odstaje od 3 innych
                                           {"key": "totals", "outcomes": [{"name": "Over", "price": 9.0, "point": 3.5, "description": "Arsenal"}]}]}]}
    calls = []

    class Bad(Exception):
        response = type("R", (), {"status_code": 400})()

    def fake(url, params):
        calls.append(params["markets"])
        if "nieznany" in params["markets"]:
            raise Bad()
        assert url.endswith("/sports/soccer_epl/events/ev10/odds"), url
        return event
    px.KEYS["faule"] = "nieznany"   # klucz, którego PropLine nie zna → pominięty, reszta działa
    try:
        msg = px.fetch(con, now, fake)
    finally:
        del px.KEYS["faule"]
    assert "1 z 1 meczów" in msg and "nieznany" in msg and "odrzucone 2" in msg and "sprzeczne 2" in msg and "opis 1" in msg and "niezgodne 3" in msg, msg
    rows = {(r["market"], r["line"], r["side"]): dict(r) for r in con.execute("SELECT * FROM pl_props")}
    g = rows[("gole", 2.5, 0)]
    assert g["pl"] == 1.97 and g["book"] == "fortuna_pl" and g["sts"] == 1.90 and g["pin"] == 1.95 and abs(g["fair"] - 0.5) < 1e-9
    assert abs(rows[("gole", 3.5, 0)]["fair"] + rows[("gole", 3.5, 1)]["fair"] - 1) < 1e-9
    assert ("gole", 0.5, 0) not in rows and ("gole", 1.5, 0) not in rows and rows[("gole", 3.5, 0)]["pl"] is None
    assert ("gole", 4.5, 0) not in rows and rows[("gole", 2.5, 0)]["pl"] == 1.97 and rows[("gole", 2.5, 1)]["book"] == "lvbet"
    assert rows[("rozne", 9.5, 0)]["pl"] is None and abs(rows[("rozne", 9.5, 0)]["fair"] - 0.5) < 1e-9 and ("rozne", 10.0, 1) in rows
    assert rows[("kartki", 4.5, 1)]["fair"] > 0.5 and rows[("btts", 0.0, 0)]["fair"] > 0.5
    dc = [rows[("dc", 0.0, i)] for i in range(3)]
    assert [d["sts"] for d in dc] == [1.30, 1.35, 1.95]
    f = con.execute("SELECT fair_h, fair_d, fair_a FROM pl_odds WHERE match_id=10").fetchone()
    assert abs(dc[0]["fair"] - (f[0] + f[1])) < 1e-9 and abs(dc[2]["fair"] - (f[1] + f[2])) < 1e-9
    lat = px.latest(con, now)
    assert set(lat) == {10} and any(q[0] == 2.5 and q[1] == 0 and q[3] == "Fortuna" for q in lat[10]["gole"])
    assert px.latest(con, now + timedelta(hours=40)) == {}   # stary odczyt nie trafia do aplikacji
    # ponowny odczyt bez linii 3,5 → znika (komplet zastępuje poprzedni)
    event["bookmakers"][0]["markets"][0] = ou("totals", [(2.5, 1.95, 1.95)])
    px.fetch(con, now + timedelta(hours=1), fake)
    assert not con.execute("SELECT 1 FROM pl_props WHERE market='gole' AND line=3.5").fetchone()
    print("✓ PropLine: rynki dodatkowe (gole, BTTS, podwójna szansa, rożne, kartki)")


def test_season_and_drift():
    from sportdata import season, model as m_, dashboard

    class Fake:   # drużyna 1 dużo silniejsza od reszty
        def expected_goals(self, h, a, comp=None):
            return (3.0, 0.3) if h == 1 else (0.3, 3.0) if a == 1 else (1.3, 1.1)
    fin = [{"home_id": 1, "away_id": 2, "home_goals": 2, "away_goals": 0},
           {"home_id": 3, "away_id": 4, "home_goals": 1, "away_goals": 1}]
    pend = [{"home_id": 2, "away_id": 1}]
    rest = season.remaining_fixtures(fin, pend, [1, 2, 3, 4])
    assert len(rest) == 12 - 2 and (2, 1) in rest and (1, 2) not in rest   # pełne „każdy z każdym” minus rozegrane
    sim = season.simulate(Fake(), "PL", fin, pend, sims=500)
    top = sim["teams"][0]
    assert top["team"] == 1 and top["first"] > 0.9 and sim["left"] == 10 and sim["rel"] == 3
    assert all(abs(sum(r[k] for r in sim["teams"]) - n) < 1e-9 for k, n in (("first", 1), ("top", 4), ("rel", 3)))
    assert season.simulate(Fake(), "PL", fin, pend, sims=500) == sim            # stałe ziarno: te same liczby
    # alarm „model się psuje”: ostatnio model dużo gorszy od rynku i zbyt pewny faworyta
    good = [(8, [0.5, 0.3, 0.2], [0.5, 0.3, 0.2], 0 if k % 2 else 1 + (k // 2) % 2) for k in range(90)]
    bad = [(2, [0.9, 0.05, 0.05], [0.4, 0.3, 0.3], 1 + k % 2) for k in range(60)]
    d = m_.drift(good + bad)
    assert "gorszy" in d["alerts"] and "zbyt_pewny" in d["alerts"] and len(dashboard.drift_warnings(d)) == 2
    calm = m_.drift(good + [(2, p, q, r) for _, p, q, r in good])
    assert calm["alerts"] == [] and dashboard.drift_warnings(calm) == [] and m_.drift(good[:10]) is None
    print("✓ symulacja sezonu i alarm kalibracji")


def test_kalendarz_i_powiadomienia():
    """Kalendarze .ics drużyn i ulubionych, poranne/wieczorne powiadomienia i alarm – każde najwyżej raz."""
    from datetime import timedelta
    from sportdata import kalendarz, notify, ulubione, coupon
    con = db.connect(Path(tempfile.mkdtemp()) / "notify.db")
    fill(con)
    now = datetime.now(timezone.utc)
    played = run.finished_matches(con)
    mod = mdl.PoissonModel().fit(played, now)
    run.predict_upcoming(con, mod, now)
    # ulubione z pliku: słowa wpisu ⊆ nazwa, bez wielkości liter; zły plik = czytelny błąd
    fav_file = Path(tempfile.mkdtemp()) / "ulubione.json"
    fav_file.write_text('{"druzyny": ["pl team 3", "Nie Ma Takiej"]}', encoding="utf-8")
    assert ulubione.team_ids(con, fav_file) == {103}
    fav_file.write_text('{"druzyny": "Arsenal"}', encoding="utf-8")
    try:
        ulubione.team_ids(con, fav_file)
        raise AssertionError("powinien być błąd")
    except ValueError as e:
        assert "listą" in str(e)
    assert ulubione.words("Łódzki KS Ruch") == {"lodzki", "ks", "ruch"}
    # kalendarze: plik na drużynę, poprawne ICS (CRLF, zawijanie ≤ 75 bajtów), prognoza w opisie
    out = Path(tempfile.mkdtemp()) / "kalendarz"
    orig = ulubione.FILE
    ulubione.FILE = fav_file
    fav_file.write_text('{"druzyny": ["PL Team 3"]}', encoding="utf-8")
    try:
        print("kalendarze:", kalendarz.build(con, now, out))
    finally:
        ulubione.FILE = orig
    text = (out / "103.ics").read_bytes().decode("utf-8")
    assert text.startswith("BEGIN:VCALENDAR\r\n") and text.rstrip().endswith("END:VCALENDAR")
    assert "Prognoza: 1 " in text and "UID:mecz-" in text and "PL Team 3" in text
    assert all(len(l.encode("utf-8")) <= 75 for l in text.split("\r\n"))
    assert text.count("BEGIN:VEVENT") == (out / "ulubione.ics").read_text(encoding="utf-8").count("BEGIN:VEVENT")
    assert kalendarz._esc("a,b;c\nd") == "a\\,b\\;c\\nd"
    # powiadomienia: bez tematu nic się nie dzieje
    assert "pominięte" in notify.send(con, now, topic="")
    sent = []
    fake = lambda topic, title, body, prio, tags: sent.append((title, body, prio))
    # mecz ulubionej drużyny dziś o 19:00 czasu polskiego, rano 6:17
    loc = now.astimezone(coupon.PL_TZ)
    morning = loc.replace(hour=6, minute=17, second=0, microsecond=0).astimezone(timezone.utc)
    kick = loc.replace(hour=19, minute=0, second=0, microsecond=0).astimezone(timezone.utc)
    mid = con.execute("SELECT id FROM matches WHERE status='TIMED' AND (home_id=103 OR away_id=103) ORDER BY utc_date").fetchone()[0]
    con.execute("UPDATE matches SET utc_date=? WHERE id=?", (kick.strftime("%Y-%m-%dT%H:%M:%SZ"), mid))
    run.predict_upcoming(con, mod, morning)
    ulubione.FILE = fav_file
    try:
        out1 = notify.send(con, morning, ["POL: brak meczów"], topic="t", sender=fake)
        assert "2" in out1 and len(sent) == 2, out1
        assert sent[0][2] == 4 and "POL" in sent[0][1]                    # alarm, wysoki priorytet
        assert "Ulubione dziś" in sent[1][1] and "19:00" in sent[1][1] and "1 " in sent[1][1]
        # drugi przebieg tego samego ranka: nic nowego (ten sam problem też nie)
        assert "nic nowego" in notify.send(con, morning + timedelta(hours=1), ["POL: brak meczów"], topic="t", sender=fake)
        # wieczorem: wynik ulubionych z oceną typu
        con.execute("UPDATE matches SET status='FINISHED', home_goals=2, away_goals=0 WHERE id=?", (mid,))
        evening = loc.replace(hour=23, minute=43, second=0, microsecond=0).astimezone(timezone.utc)
        notify.send(con, evening, [], topic="t", sender=fake)
        assert "Wyniki ulubionych" in sent[-1][1] and "2:0" in sent[-1][1] and "typ" in sent[-1][1]
        # nieudana wysyłka nie jest zapisana → ponowienie w następnym przebiegu
        def broken(*a):
            raise OSError("brak sieci")
        con.execute("DELETE FROM notifications WHERE kind='wieczor'")
        try:
            notify.send(con, evening, [], topic="t", sender=broken)
        except OSError:
            pass
        assert not con.execute("SELECT 1 FROM notifications WHERE kind='wieczor'").fetchone()
    finally:
        ulubione.FILE = orig
    print("✓ kalendarze .ics i powiadomienia ntfy")


def test_markets():
    """Rożne, kartki, faule, strzały: model lepszy od średniej ligi na danych z ukrytą „siłą” drużyn,
    prognozy przed meczem, faktyczne sumy po meczu i karta w zakładce Model."""
    from sportdata import markets, dashboard
    con = db.connect(Path(tempfile.mkdtemp()) / "markets.db")
    fill(con)
    now = datetime.now(timezone.utc)
    sm, bt = markets.run(con, now)
    r = bt["markets"]["rozne"]
    print("rynki statystyczne:", {k: (v["n"], round(v["model"], 4), round(v["base"], 4)) for k, v in bt["markets"].items()})
    assert r["n"] > 50 and r["model"] < r["base"]
    assert bt["markets"]["faule"]["model"] < bt["markets"]["faule"]["base"]
    # rozkład: ujemny dwumian sumuje się do 1, linia = średnia ligi w dół + 0,5
    assert abs(sum(markets.nb_pmf(k, 9.8, 72.0) for k in range(80)) - 1) < 1e-9
    assert markets.line_for(9.8) == 9.5 and markets.line_for(4.1) == 4.5
    ids = [x["id"] for x in con.execute("SELECT id FROM matches WHERE status='TIMED'")]
    pred = markets.predict_upcoming(con, sm, now, ids)
    assert pred and all(0 < p["rozne"]["p_over"] < 1 and p["kartki"]["exp"] > 0 for p in pred.values())
    assert len(con.execute("SELECT * FROM stat_predictions").fetchall()) == len(pred)
    # drużyna bez historii: brak prognozy zamiast zgadywania
    assert sm.predict("PL", 999999, 100, now.date()) is None
    m = mdl.PoissonModel().fit(run.finished_matches(con), now)
    dashboard.build(con, m, None, now, None, None, None, {"pred": pred, "backtest": bt})
    html = (ROOT / "docs" / "index.html").read_text(encoding="utf-8")
    assert '"sm":{' in html and '"sm_done":{' in html and '"markets":{"meta"' in html
    print("✓ rożne, kartki, faule, strzały")


def test_finished_not_reverted():
    """3.12.2026: football-data.org oddało rozegrane mecze jako TIMED bez wyniku – baza ma zachować wyniki,
    a ręczne korekty przywracają wynik tylko meczom bez wyniku."""
    from sportdata import config, korekty
    from sportdata.sources import football_data as fd, cups
    con = db.connect(Path(tempfile.mkdtemp()) / "revert.db")
    team = lambda i: {"id": i, "name": f"T{i}", "shortName": f"T{i}", "tla": "T", "crest": None}
    api = lambda status, hg, ag: {"matches": [{"id": 1, "utcDate": "2026-12-02T20:00:00Z", "status": status,
        "matchday": 13, "stage": "REGULAR_SEASON", "season": {"startDate": "2026-08-01"},
        "homeTeam": team(10), "awayTeam": team(11), "score": {"fullTime": {"home": hg, "away": ag},
                                                          "halfTime": {"home": 1, "away": 0}}}]}
    config.LEAGUES.setdefault("PL", {"country": "England"})
    saved = fd.get_json, fd.FOOTBALL_DATA_TOKEN
    fd.FOOTBALL_DATA_TOKEN = "x"
    q = lambda: tuple(con.execute("SELECT status, home_goals, away_goals FROM matches WHERE id=1").fetchone())
    try:
        fd.get_json = lambda *a, **k: api("FINISHED", 2, 0)
        fd.fetch_matches(con, "PL")
        assert q() == ("FINISHED", 2, 0)
        fd.get_json = lambda *a, **k: api("TIMED", None, None)          # błąd źródła
        fd.fetch_matches(con, "PL")
        assert q() == ("FINISHED", 2, 0), q()
        fd.get_json = lambda *a, **k: api("FINISHED", 3, 0)             # poprawka wyniku nadal przechodzi
        fd.fetch_matches(con, "PL")
        assert q() == ("FINISHED", 3, 0), q()
    finally:
        fd.get_json, fd.FOOTBALL_DATA_TOKEN = saved
    # korekty: mecz bez wyniku dostaje wynik z pliku, mecz z wynikiem zostaje bez zmian
    con.execute("INSERT INTO matches (id, competition, season, utc_date, status, home_id, away_id) "
                "VALUES (2, 'PL', 2026, '2026-12-02T19:30:00Z', 'TIMED', 10, 11)")
    f = Path(tempfile.mkdtemp()) / "korekty.json"
    f.write_text(json.dumps({"mecze": [{"id": 1, "mecz": "A", "wynik": "0:0"}, {"id": 2, "mecz": "B", "wynik": "2:1"}]}),
                 encoding="utf-8")
    assert korekty.apply(con, f) == "przywrócono 1: B"
    assert q() == ("FINISHED", 3, 0)
    assert tuple(con.execute("SELECT status, home_goals, away_goals FROM matches WHERE id=2").fetchone()) == ("FINISHED", 2, 1)
    assert korekty.apply(con, f) == "nic do poprawy"
    # plik w repo jest poprawny
    assert korekty.apply(db.connect(Path(tempfile.mkdtemp()) / "k.db")) == "nic do poprawy"
    print("✓ zakończone mecze nie wracają do „nierozegranych”, korekty wyników")


def test_typ_remisu():
    from sportdata.model import pick, draw_flag, draws_report, DRAW_GAP
    assert pick([0.50, 0.30, 0.20]) == 0 and pick([0.20, 0.30, 0.50]) == 2
    assert pick([0.36, 0.33, 0.31]) == 1                       # remis 3 pp za faworytem → X
    assert pick([0.40, 0.40 - DRAW_GAP, 0.20 + DRAW_GAP]) == 1  # dokładnie na progu → X
    assert pick([0.45, 0.30, 0.25]) == 0                       # 15 pp straty → faworyt
    assert draw_flag([0.35, 0.31, 0.34]) and not draw_flag([0.5, 0.25, 0.25])
    r = draws_report([([0.36, 0.33, 0.31], 1), ([0.6, 0.25, 0.15], 0), ([0.4, 0.31, 0.29], 2)])
    assert r["x_n"] == 1 and r["x_hits"] == 1 and r["flag_n"] == 2 and r["draws"] == 1
    print("✓ typ X przy wyrównanym meczu, znacznik 🤝")



def test_sily_z_kursow():
    """Siły drużyn z kursów: λ odtwarzają szanse rynku, model ocenia drużyny jak rynek, mecze bez kursu dostają 'sily'."""
    import math
    from datetime import timedelta
    from sportdata import sily
    from sportdata.model import PoissonModel
    # λ → szanse → λ: odwrotność rozkładu Poissona
    for lh, la in ((1.6, 1.1), (0.7, 2.4), (2.9, 0.4)):
        pm = PoissonModel(goals_shrink=1.0)
        pm.mu, pm.home_adv, pm.att, pm.dfn = 1.0, 1.0, {1: lh, 2: la}, {1: 1.0, 2: 1.0}
        p = pm.predict(1, 2)
        a, b = sily.lambdas([p["p_home"], p["p_draw"], p["p_away"]], p["p_over25"])
        assert abs(a - lh) < 0.02 and abs(b - la) < 0.02, (lh, la, a, b)
    a, b = sily.lambdas([0.45, 0.27, 0.28], None, total=2.5)   # bez O/U: suma = średnia rozgrywek
    assert abs(a + b - 2.5) < 1e-9 and a > b
    # drużyny o znanej sile; kursy z prawdziwych λ (bez marży) – gole losowe nie są potrzebne
    now = datetime(2026, 12, 1, tzinfo=timezone.utc)
    force = {t: 0.6 + 0.08 * t for t in range(10)}
    played = []
    for d in range(120):
        h, a_ = d % 10, (d * 3 + 1) % 10
        if h == a_:
            continue
        lh, la = 1.35 * force[h] / force[a_] ** 0.5, 1.1 * force[a_] / force[h] ** 0.5
        pm = PoissonModel(goals_shrink=1.0)
        pm.mu, pm.home_adv, pm.att, pm.dfn = 1.0, 1.0, {1: lh, 2: la}, {1: 1.0, 2: 1.0}
        p = pm.predict(1, 2)
        played.append(dict(id=d, home=h, away=a_, hg=1, ag=1, comp="XX",
                           date=(now - timedelta(days=120 - d)).isoformat(),
                           odds=[1 / p["p_home"], 1 / p["p_draw"], 1 / p["p_away"]], odds_pre=None,
                           ou_closing=[1 / p["p_over25"], 1 / (1 - p["p_over25"])], ou_pre=None))
    r = sily.MarketRatings().fit(played, now)
    hi, lo = r.predict(9, 0, "XX"), r.predict(0, 9, "XX")
    assert hi and lo and hi[0] > 0.5 and lo[2] > 0.4 and hi[0] > lo[0] + 0.25, (hi, lo)
    assert abs(sum(hi) - 1) < 1e-9
    assert r.predict(9, 0, "CL") is None          # rozgrywki bez historii kursów → zostaje model goli
    assert r.predict(9, 55, "XX") is None         # nieznana drużyna
    assert "XX" in str(r)
    print("✓ siły z kursów:", [round(x, 3) for x in hi])


def test_kalibracja():
    """Codzienna kontrola kalibracji: nowa wersja kontra poprzednia na tych samych meczach, alarm i powiadomienie."""
    import random
    from datetime import timedelta
    from sportdata import kalibracja, dashboard, notify
    con = db.connect(Path(tempfile.mkdtemp()) / "kal.db")
    rnd = random.Random(7)
    t0 = datetime(2026, 12, 1, 8, tzinfo=timezone.utc)
    deploy = t0 + timedelta(days=1)
    stamp = lambda t: t.isoformat(timespec="seconds")

    def fill_(n, worse):
        con.execute("DELETE FROM matches"); con.execute("DELETE FROM prediction_log"); con.execute("DELETE FROM model_versions")
        for i in range(n):
            start = deploy + timedelta(days=1, hours=i)
            hg, ag = rnd.choice([(2, 0), (1, 1), (0, 1), (3, 1), (1, 0)])
            con.execute("INSERT INTO matches (id, competition, utc_date, status, home_id, away_id, home_goals, away_goals) "
                        "VALUES (?,?,?,?,?,?,?,?)", (i + 1, "PL", start.strftime("%Y-%m-%dT%H:%M:%SZ"), "FINISHED", 1, 2, hg, ag))
            r = 0 if hg > ag else 1 if hg == ag else 2
            good = [0.2, 0.2, 0.2]; good[r] = 0.6
            bad = [0.4, 0.4, 0.4]; bad[r] = 0.2
            new = bad if worse else good
            log = lambda t, v, p, ou: con.execute("INSERT INTO prediction_log (match_id, created_at, model_version, p_home, p_draw, p_away, "
                                                  "m_home, m_draw, m_away, p_over25) VALUES (?,?,?,?,?,?,?,?,?,?)",
                                                  (i + 1, stamp(t), v, *p, *p, ou))
            log(t0, "A+1", good, 0.5)                                  # stara wersja: wcześniejsza prognoza
            log(deploy - timedelta(hours=1), "A+1", good, 0.5)         # … i ostatnia przed wdrożeniem
            log(deploy + timedelta(hours=1), "B+2", new, 0.5)          # nowa: pierwsza po wdrożeniu (ta się liczy)
            log(start - timedelta(hours=1), "B+2", good, 0.5)          # tuż przed meczem (do porównania nie wchodzi)
            log(start + timedelta(hours=1), "B+2", bad, 0.5)           # po starcie – pomijana
        con.commit()

    fill_(10, True)
    k = kalibracja.check(con)
    assert k["status"] == "zbiera" and k["current"]["n"] == 10 and not kalibracja.warnings(k)
    fill_(40, False)
    k = kalibracja.check(con)
    assert k["status"] == "lepsza" or k["current"]["ll"]["diff"] == 0, k["current"]
    fill_(40, True)
    k = kalibracja.check(con)
    assert k["status"] == "gorsza" and k["alerts"] == ["1x2"] and k["current"]["ll"]["lo"] > 0, k["current"]
    assert k["current"]["ll_ou"]["diff"] == 0                          # O/U bez zmian → bez alarmu
    w = kalibracja.warnings(k)
    assert len(w) == 1 and "B" in w[0] and "gorzej" in w[0], w
    assert "gorsza" in kalibracja.summary(k)
    v = {x["version"]: x for x in k["versions"]}
    assert v["A+1"]["n"] == 40 and v["B+2"]["n"] == 40
    sent = []
    fake = lambda topic, title, body, prio, tags: sent.append((title, body, prio))
    noon = datetime(2026, 12, 9, 12, tzinfo=timezone.utc)
    notify.send(con, noon, [], topic="t", sender=fake, kal=k)
    assert any("gorsza" in t and p == 4 for t, _, p in sent), sent
    n = len(sent)
    notify.send(con, noon + timedelta(hours=2), [], topic="t", sender=fake, kal=k)   # raz dziennie
    assert len(sent) == n
    assert not dashboard.drift_warnings(None)
    print("✓ kontrola kalibracji wersji modelu")

def test_eliminacja():
    from sportdata import eliminacja as el
    assert el.struck([0.6, 0.25, 0.15]) == 2 and el.struck([0.2, 0.3, 0.5]) == 0
    i = el.info([0.7, 0.22, 0.08])
    assert i["x"] == 2 and i["dc"] == 0 and abs(i["p"] - 0.92) < 1e-9 and i["h"] == el.HIST[1][1]   # 8% → przedział 8–12%
    assert el.info([0.34, 0.33, 0.33])["h"] == el.HIST[-1][1]
    assert el.DC_OF == {0: 2, 1: 1, 2: 0}
    acc = el.new_live()
    el.add_live(acc, [0.7, 0.2, 0.1], 0, True)     # skreślony 2, wynik 1 → trafiona, pewne skreślenie (< 12%)
    el.add_live(acc, [0.5, 0.3, 0.2], 2, False)    # skreślony 2, wynik 2 → nietrafiona
    assert acc["n"] == 2 and acc["hits"] == 1 and acc["single"] == 1 and acc["sure_n"] == 1 and acc["sure_hits"] == 1
    assert abs(acc["exp"] - 1.7) < 1e-9
    m = el.meta(0.12)
    assert 1.13 < m["break_even"] < 1.14 and m["hist"][-1][0] is None
    print("✓ eliminacja (skreślony wynik → podwójna szansa)")


if __name__ == "__main__":
    test_leagues_file()
    test_csv_source()
    test_schedules()
    test_all()
    test_odds()
    test_cups_and_health()
    test_coupon()
    test_stats_clv_versions()
    test_journal()
    test_propline()
    test_propline_rynki()
    test_oddsapi()
    test_season_and_drift()
    test_kalendarz_i_powiadomienia()
    test_markets()
    test_finished_not_reverted()
    test_typ_remisu()
    test_eliminacja()
    test_kalibracja()
    test_sily_z_kursow()
    print("OK")
