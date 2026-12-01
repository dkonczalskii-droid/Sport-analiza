"""Codzienny przebieg: pobierz → przelicz model → zapisz prognozy → wygeneruj dashboard.
Uruchomienie:  python -m sportdata.run            (pełny przebieg)
               python -m sportdata.run --offline  (bez pobierania, tylko model + dashboard)"""
import argparse
import sys
import traceback
from datetime import datetime, timedelta, timezone
from . import db, model as mdl, dashboard
from .config import LEAGUES, UPCOMING_DAYS, iso
from .sources import football_data, football_data_csv, schedules, weather, injuries


def current_season(now):
    return now.year if now.month >= 7 else now.year - 1


def step(name, fn, *args):
    print(f"▶ {name}")
    try:
        out = fn(*args)
        print(f"  ✓ {out}")
        return out
    except Exception as e:
        print(f"  ✗ {e}")
        traceback.print_exc(limit=1)
        return None


def fetch_all(con, now):
    season = current_season(now)
    ok = 0
    csv_codes = [c for c, lg in LEAGUES.items() if lg["source"] == "football-data.co.uk"]
    for code in csv_codes:
        has_prev = con.execute("SELECT 1 FROM matches WHERE competition=? AND season=? LIMIT 1",
                               (code, season - 1)).fetchone()
        first = season if has_prev else season - 1   # pierwszy przebieg: też poprzedni sezon
        if code in football_data_csv.MAIN and not has_prev:
            step(f"{code}: sezon {season - 1}/{season - 1 - 1999:02d} (historia, football-data.co.uk)",
                 football_data_csv.fetch_results, con, code, season - 1)
            first = season
        ok += step(f"{code}: wyniki (football-data.co.uk)",
                   football_data_csv.fetch_results, con, code, first) is not None
    # pełny terminarz z drugiego źródła; gdy go nie ma albo zawiedzie – najbliższa kolejka z football-data.co.uk
    only_next_round = []
    for code in csv_codes:
        spec = LEAGUES[code]["terminarz"]
        if not spec or step(f"{code}: terminarz sezonu ({next(iter(spec))})",
                            schedules.fetch_schedule, con, code, season) is None:
            only_next_round.append(code)
    if only_next_round:
        step("najbliższa kolejka (football-data.co.uk)", football_data_csv.fetch_fixtures, con, only_next_round, season)
    for code, lg in LEAGUES.items():
        if lg["source"] != "football-data.org":
            continue
        # pierwszy przebieg: poprzedni sezon jako historia dla modelu
        has_prev = con.execute("SELECT 1 FROM matches WHERE competition=? AND season=? LIMIT 1",
                               (code, season - 1)).fetchone()
        if not has_prev:
            step(f"{code}: sezon {season - 1}/{season - 1 - 1999:02d} (historia)",
                 football_data.fetch_matches, con, code, season - 1)
        ok += step(f"{code}: bieżący sezon", football_data.fetch_matches, con, code) is not None
        no_venues = not con.execute(
            """SELECT 1 FROM teams t JOIN matches m ON m.home_id=t.id
               WHERE m.competition=? AND t.venue IS NOT NULL LIMIT 1""", (code,)).fetchone()
        if no_venues or now.weekday() == 0:   # stadiony odświeżane w poniedziałki
            step(f"{code}: kluby i stadiony", football_data.fetch_teams, con, code)
    step("geolokalizacja stadionów", weather.geocode_teams, con)
    step("pogoda", weather.fetch_weather, con)
    step("kontuzje (opcjonalnie)", injuries.fetch_injuries, con, season)
    return ok


def finished_matches(con):
    return [dict(home=r["home_id"], away=r["away_id"], hg=r["home_goals"], ag=r["away_goals"],
                 date=r["utc_date"])
            for r in con.execute("""SELECT * FROM matches WHERE status='FINISHED'
                                     AND home_goals IS NOT NULL ORDER BY utc_date""")]


def predict_upcoming(con, model, now):
    horizon = iso(now + timedelta(days=UPCOMING_DAYS))
    rows = con.execute("""SELECT id, home_id, away_id FROM matches
                          WHERE status IN ('SCHEDULED','TIMED') AND utc_date > ? AND utc_date < ?""",
                       (iso(now), horizon)).fetchall()
    stamp = now.isoformat(timespec="seconds")
    for r in rows:
        p = model.predict(r["home_id"], r["away_id"])
        # nadpisujemy tylko przed meczem → w bazie zostaje ostatnia prognoza sprzed startu
        con.execute("INSERT OR REPLACE INTO predictions VALUES (?,?,?,?,?,?,?,?,?,?)",
                    (r["id"], p["p_home"], p["p_draw"], p["p_away"], p["exp_home"], p["exp_away"],
                     p["p_over25"], p["p_btts"], p["top_score"], stamp))
    con.commit()
    return len(rows)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--offline", action="store_true", help="bez pobierania danych")
    ap.add_argument("--backtest-weeks", type=int, default=12)
    args = ap.parse_args()
    now = datetime.now(timezone.utc)
    con = db.connect()
    fetched = None if args.offline else fetch_all(con, now)
    played = finished_matches(con)
    print(f"▶ model: {len(played)} rozegranych meczów")
    model = mdl.PoissonModel().fit(played, now)
    print(f"  μ={model.mu:.3f}  przewaga gospodarza={model.home_adv:.3f}")
    step("prognozy", predict_upcoming, con, model, now)
    bt = step("backtest", mdl.backtest, played, now, args.backtest_weeks)
    step("dashboard", dashboard.build, con, model, bt, now)
    if fetched == 0:
        sys.exit("Nie udało się pobrać żadnej ligi – sprawdź FOOTBALL_DATA_TOKEN i log powyżej.")


if __name__ == "__main__":
    main()
