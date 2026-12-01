"""Codzienny przebieg: pobierz → przelicz model → zapisz prognozy → wygeneruj dashboard.
Uruchomienie:  python -m sportdata.run            (pełny przebieg)
               python -m sportdata.run --offline  (bez pobierania, tylko model + dashboard)"""
import argparse
import sys
import traceback
from datetime import datetime, timedelta, timezone
from . import db, model as mdl, dashboard, odds, health, coupon, value
from .config import LEAGUES, UPCOMING_DAYS, iso
from .sources import football_data, football_data_csv, schedules, cups, weather, injuries


def current_season(now):
    return now.year if now.month >= 7 else now.year - 1


FAILED = []   # nazwy kroków zakończonych błędem → kontrola lig (health.py)


def step(name, fn, *args):
    print(f"▶ {name}")
    try:
        out = fn(*args)
        print(f"  ✓ {out}")
        return out
    except Exception as e:
        FAILED.append(name)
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
    # puchary z OpenLigaDB – po ligach krajowych, bo drużyny dopasowujemy do tych już w bazie
    for code, lg in LEAGUES.items():
        if lg["source"] == "openligadb":
            ok += step(f"{code}: sezon (OpenLigaDB)", cups.fetch_cup, con, code, season) is not None
    # kursy bukmacherów dla lig z football-data.org (ligi z CSV mają je razem z wynikami)
    odds_codes = [c for c in LEAGUES if LEAGUES[c]["source"] == "football-data.org" and c in football_data_csv.ODDS_DIV]
    for code in odds_codes:
        step(f"{code}: kursy (football-data.co.uk)", football_data_csv.fetch_odds, con, code, season)
    # kursy przed meczem; ligi z CSV z pełnym terminarzem nie czytały pliku najbliższej kolejki, więc też tutaj
    fixture_odds = odds_codes + [c for c in csv_codes if c not in only_next_round]
    if fixture_odds:
        step("kursy przed meczem (football-data.co.uk)", football_data_csv.fetch_fixture_odds, con, fixture_odds)
    step("geolokalizacja stadionów", weather.geocode_teams, con)
    step("pogoda", weather.fetch_weather, con)
    step("kontuzje (opcjonalnie)", injuries.fetch_injuries, con, season)
    return ok


def finished_matches(con):
    """Rozegrane mecze dla modelu; "odds" = kursy zamknięcia, "odds_pre" = kursy przed meczem,
    "odds_best" = najlepszy kurs przed meczem, "odds_avg" = średni kurs rynku przed meczem (gdy są)."""
    book = odds.by_match(con)
    out = []
    for r in con.execute("""SELECT * FROM matches WHERE status='FINISHED'
                            AND home_goals IS NOT NULL ORDER BY utc_date"""):
        o = book.get(r["id"], {})
        out.append(dict(id=r["id"], home=r["home_id"], away=r["away_id"], hg=r["home_goals"], ag=r["away_goals"],
                        date=r["utc_date"], comp=r["competition"], odds=o.get("closing"), odds_pre=o.get("pre"),
                        odds_best=o.get("best"), odds_avg=o.get("avg"), ou_pre=o.get("ou_pre"), ou_best=o.get("ou_best"),
                        ou_closing=o.get("ou_closing")))
    return out


def predict_upcoming(con, model, now, blend_w=1.0):
    """Prognozy na najbliższe dni. Gdy mecz ma kursy przed meczem, prognoza = model połączony z rynkiem
    (waga modelu `blend_w` dobrana w backteście); bez kursów – sam model."""
    book = odds.by_match(con)
    horizon = iso(now + timedelta(days=UPCOMING_DAYS))
    rows = con.execute("""SELECT id, competition, home_id, away_id FROM matches
                          WHERE status IN ('SCHEDULED','TIMED') AND utc_date > ? AND utc_date < ?""",
                       (iso(now), horizon)).fetchall()
    stamp = now.isoformat(timespec="seconds")
    for r in rows:
        p = model.predict(r["home_id"], r["away_id"], r["competition"])
        raw = [p["p_home"], p["p_draw"], p["p_away"]]
        market = mdl.market_probs((book.get(r["id"]) or {}).get("pre"))
        final = mdl.blend(raw, market, blend_w)
        # nadpisujemy tylko przed meczem → w bazie zostaje ostatnia prognoza sprzed startu
        con.execute("""INSERT OR REPLACE INTO predictions (match_id, p_home, p_draw, p_away, exp_home, exp_away,
                           p_over25, p_btts, top_score, created_at, m_home, m_draw, m_away, blend_w)
                       VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (r["id"], *final, p["exp_home"], p["exp_away"], p["p_over25"], p["p_btts"], p["top_score"],
                     stamp, *raw, blend_w if market else 1.0))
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
    print(f"  μ={model.mu:.3f}  przewaga gospodarza={model.home_adv:.3f} (wspólne)")
    for c, lg in sorted(model.league.items()):
        print(f"  {c}: μ={lg['mu']:.3f}  H={lg['home_adv']:.3f}  ({lg['n']} meczów)")
    bt = step("backtest", mdl.backtest, played, now, args.backtest_weeks)
    blend_w = (bt or {}).get("blend", {}) or {}
    blend_w = blend_w.get("w", 1.0)
    print(f"  waga modelu w prognozie łączonej z kursami: {blend_w:.2f} (0 = same kursy, 1 = sam model)")
    step("prognozy", predict_upcoming, con, model, now, blend_w)
    step("typy value (zapis przed meczem)", value.track, con, now)
    # kupon dnia: najpierw rozliczenie poprzednich (wyniki już pobrane), potem nowy – raz dziennie, bez poprawek
    step("rozliczenie kuponów", coupon.settle, con, now)
    step("kupon dnia", coupon.make_today, con, model, now, odds.by_match(con), ((bt or {}).get("ou") or {}).get("w", 0.0))
    coupon_bt = step("backtest kuponu", coupon.backtest, played, now, 52)
    problems = warnings = None
    if not args.offline:
        problems, warnings = health.check(con, FAILED, now, current_season(now))
        step("kontrola lig", health.report, problems, warnings)
    step("dashboard", dashboard.build, con, model, bt, now, problems, coupon_bt, warnings)
    if fetched == 0:
        sys.exit("Nie udało się pobrać żadnej ligi – sprawdź FOOTBALL_DATA_TOKEN i log powyżej.")


if __name__ == "__main__":
    main()
