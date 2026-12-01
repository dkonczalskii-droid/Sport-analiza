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
    from sportdata import dashboard
    out = dashboard.build(con, m, bt, now)
    html = (ROOT / "docs" / "index.html").read_text(encoding="utf-8")
    assert "/*__DATA__*/null" not in html and "Jan Kowalski" in html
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


MAIN_CSV = """Div,Date,Time,HomeTeam,AwayTeam,FTHG,FTAG,FTR,HTHG,HTAG,HTR,B365H
D2,01/08/2026,12:30,Hamburg,Hertha,2,1,H,1,0,H,1.9
D2,08/08/2026,17:30,Hertha,Paderborn,0,0,D,0,0,D,2.1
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


if __name__ == "__main__":
    test_leagues_file()
    test_csv_source()
    test_schedules()
    test_all()
    print("OK")
