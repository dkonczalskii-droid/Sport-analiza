"""Codzienny przebieg: pobierz → przelicz model → zapisz prognozy → wygeneruj dashboard.
Uruchomienie:  python -m sportdata.run            (pełny przebieg)
               python -m sportdata.run --offline  (bez pobierania, tylko model + dashboard)
               python -m sportdata.run --kursy    (szybki przebieg przed meczami: świeże kursy PropLine 1X2,
                                                   prognozy, value, strona – bez wyników, rynków dodatkowych i powiadomień)"""
import argparse
import sys
import traceback
from datetime import datetime, timedelta, timezone
from . import db, korekty, sily, model as mdl, dashboard, odds, health, coupon, value, clv, journal, kalendarz, notify, markets, kalibracja
from .config import LEAGUES, UPCOMING_DAYS, iso
from .sources import football_data, football_data_csv, schedules, cups, weather, injuries, propline, propline_rynki, oddsapi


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
    # wyniki, które źródło zgubiło – ręcznie w data/korekty_wynikow.json (tylko mecze bez wyniku w bazie)
    step("korekty wyników (data/korekty_wynikow.json)", korekty.apply, con)
    # kursy bukmacherów dla lig z football-data.org (ligi z CSV mają je razem z wynikami)
    odds_codes = [c for c in LEAGUES if LEAGUES[c]["source"] == "football-data.org" and c in football_data_csv.ODDS_DIV]
    for code in odds_codes:
        step(f"{code}: kursy (football-data.co.uk)", football_data_csv.fetch_odds, con, code, season)
    # rożne, kartki, faule, strzały (markets.py) poprzedniego sezonu – raz, jako historia; bieżący sezon przychodzi
    # razem z wynikami (ligi z CSV) i kursami (ligi z football-data.org)
    for code in odds_codes + [c for c in csv_codes if c in football_data_csv.MAIN]:
        if not con.execute("SELECT 1 FROM match_stats WHERE competition=? AND day < ? LIMIT 1",
                           (code, f"{season}-07-01")).fetchone():
            fn = football_data_csv.fetch_odds if code in odds_codes else football_data_csv.fetch_results
            step(f"{code}: statystyki sezonu {season - 1}/{season - 2000:02d} (historia)", fn, con, code, season - 1)
    # kursy przed meczem; ligi z CSV z pełnym terminarzem nie czytały pliku najbliższej kolejki, więc też tutaj
    fixture_odds = odds_codes + [c for c in csv_codes if c not in only_next_round]
    if fixture_odds:
        step("kursy przed meczem (football-data.co.uk)", football_data_csv.fetch_fixture_odds, con, fixture_odds)
    # STS, Fortuna, Superbet, LV BET, Totalbet i Pinnacle (PropLine, darmowy plan) – do wirtualnego dziennika
    step("kursy polskich bukmacherów (PropLine)", propline.fetch, con, now)
    # gole O/U, obie strzelą, podwójna szansa, rożne, kartki – 1 zapytanie na mecz z najbliższych 60 h
    step("kursy rynków dodatkowych (PropLine)", propline_rynki.fetch, con, now)
    # puchary, których PropLine nie zwraca: The Odds API (darmowy plan, ok. 6 kredytów dziennie, tylko pełne przebiegi)
    step("kursy pucharów (The Odds API, zapas)", oddsapi.fetch, con, now)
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


def predict_upcoming(con, model, now, blend_w=1.0, ratings=None):
    """Prognozy na najbliższe dni. Gdy mecz ma kursy przed meczem, prognoza = model połączony z rynkiem
    (waga modelu `blend_w` dobrana w backteście). Rynek = świeży Pinnacle z PropLine, gdy jest
    (`model.market_for`), inaczej średnia „pre”; źródło w predictions.mkt_src. Bez kursów (od 2026.12.9) –
    siły drużyn z kursów poprzednich meczów (`sily.MarketRatings`, mkt_src „sily”), a gdy ich brak (puchary) – sam model.
    `predictions` trzyma ostatnią prognozę sprzed startu (rozegranych meczów nie ruszamy), a każda nowa prognoza
    (inna wersja modelu, inne liczby albo kurs) jest dopisywana do `prediction_log` – historia się nie gubi."""
    book = odds.by_match(con)
    pl = propline.latest(con)
    horizon = iso(now + timedelta(days=UPCOMING_DAYS))
    rows = con.execute("""SELECT id, competition, home_id, away_id FROM matches
                          WHERE status IN ('SCHEDULED','TIMED') AND utc_date > ? AND utc_date < ?""",
                       (iso(now), horizon)).fetchall()
    stamp = now.isoformat(timespec="seconds")
    ver = mdl.version()
    logged = 0
    for r in rows:
        p = model.predict(r["home_id"], r["away_id"], r["competition"])
        raw = [p["p_home"], p["p_draw"], p["p_away"]]
        pre = (book.get(r["id"]) or {}).get("pre")
        market, src = mdl.market_for(pre, pl.get(r["id"]), now)
        if market:
            final, w = mdl.blend(raw, market, blend_w), blend_w
        else:
            # brak rynku: siły z kursów zamiast modelu goli (mieszanka z modelem goli nic nie dawała – waga 0)
            rated = ratings.predict(r["home_id"], r["away_id"], r["competition"]) if ratings else None
            final, w, src = (rated, 0.0, "sily") if rated else (list(raw), 1.0, None)
        taken = pre if pre and mdl.market_probs(pre) else (None, None, None)   # kurs do gry/CLV: średnia „pre”
        # nadpisujemy tylko przed meczem → w bazie zostaje ostatnia prognoza sprzed startu
        con.execute("""INSERT OR REPLACE INTO predictions (match_id, p_home, p_draw, p_away, exp_home, exp_away,
                           p_over25, p_btts, top_score, created_at, m_home, m_draw, m_away, blend_w,
                           model_version, odds_h, odds_d, odds_a, mkt_src)
                       VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (r["id"], *final, p["exp_home"], p["exp_away"], p["p_over25"], p["p_btts"], p["top_score"],
                     stamp, *raw, w, ver, *taken, src))
        last = con.execute("""SELECT model_version, p_home, p_draw, p_away, m_home, odds_h, odds_d, odds_a
                              FROM prediction_log WHERE match_id=? ORDER BY created_at DESC LIMIT 1""",
                           (r["id"],)).fetchone()
        sig = lambda v: tuple(None if x is None else round(x, 4) for x in v)
        if last is None or last["model_version"] != ver or \
                sig(last[1:]) != sig((*final, raw[0], *taken)):
            con.execute("""INSERT OR IGNORE INTO prediction_log VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                        (r["id"], stamp, ver, *final, *raw, w, p["exp_home"], p["exp_away"], p["p_over25"], *taken))
            logged += 1
    con.execute("""INSERT INTO model_versions (version, first_seen, last_seen, notes) VALUES (?,?,?,?)
                   ON CONFLICT(version) DO UPDATE SET last_seen=excluded.last_seen""",
                (ver, stamp, stamp, mdl.MODEL_NOTES.get(mdl.MODEL_VERSION)))
    con.commit()
    print(f"  wersja modelu {ver}: {len(rows)} prognoz, {logged} nowych wpisów w historii prognoz")
    return len(rows)


def _ratings(con, played, now):
    return sily.MarketRatings().fit(played, now, sily.pl_fair_finished(con))


def stat_markets(con, now):
    """Model sum rożnych, kartek, fauli i strzałów (markets.py): backtest + prognozy nadchodzących meczów."""
    model, bt = markets.run(con, now)
    ids = [r["id"] for r in con.execute("""SELECT id FROM matches WHERE status IN ('SCHEDULED','TIMED')
                                           AND utc_date > ? AND utc_date < ?""",
                                        (iso(now), iso(now + timedelta(days=UPCOMING_DAYS))))]
    pred = markets.predict_upcoming(con, model, now, ids) if ids else {}
    summary = f"{len(pred)} prognoz; backtest: " + (", ".join(
        f"{k} {v['n']} meczów, log-loss {v['model']:.4f} vs średnia ligi {v['base']:.4f}"
        for k, v in ((bt or {}).get("markets") or {}).items()) or "brak meczów w oknie")
    return _Summary({"pred": pred, "backtest": bt}, summary)


def calibration_check(con, now):
    """Codzienna kontrola kalibracji (kalibracja.py): nowa wersja modelu kontra poprzednia na rozegranych meczach."""
    k = kalibracja.check(con, now)
    return _Summary(k or {}, kalibracja.summary(k))


class _Summary(dict):
    """Wynik kroku z krótkim opisem do logu (step drukuje wynik, a słownik prognoz jest długi)."""
    def __init__(self, data, text):
        super().__init__(data)
        self.text = text

    def __str__(self):
        return self.text


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--offline", action="store_true", help="bez pobierania danych")
    # Kursy bliżej meczu są lepsze (archiwum 20 tys. meczów: zamknięcie vs „pre” −0,003 log-loss), a dwa pełne
    # przebiegi dziennie czytają Pinnacle zwykle 8–15 h przed wieczornymi meczami. Dodatkowe szybkie przebiegi
    # (workflow, 4× dziennie) odświeżają tylko 1X2 z PropLine: ok. 15 zapytań na przebieg z 1000 dziennie.
    ap.add_argument("--kursy", action="store_true", help="tylko świeże kursy PropLine (1X2) + prognozy i strona")
    ap.add_argument("--backtest-weeks", type=int, default=12)
    args = ap.parse_args()
    now = datetime.now(timezone.utc)
    con = db.connect()
    if args.kursy:
        step("kursy polskich bukmacherów i Pinnacle (PropLine, szybki przebieg)", propline.fetch, con, now)
        fetched = None
    else:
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
    ratings = step("siły drużyn z kursów (dla meczów bez kursu)", _ratings, con, played, now)
    step("prognozy", predict_upcoming, con, model, now, blend_w, ratings)
    stat = step("rożne, kartki, faule, strzały (prognozy informacyjne)", stat_markets, con, now)
    step("typy value (zapis przed meczem)", value.track, con, now)
    step("wirtualny dziennik (zapis przed meczem)", journal.track, con, now)
    # kupon dnia: najpierw rozliczenie poprzednich (wyniki już pobrane), potem nowy – raz dziennie, bez poprawek
    step("rozliczenie kuponów", coupon.settle, con, now)
    step("kupon dnia", coupon.make_today, con, model, now, odds.by_match(con), ((bt or {}).get("ou") or {}).get("w", 0.0))
    coupon_bt = step("backtest kuponu", coupon.backtest, played, now, 52)
    step("kalendarze meczów (.ics)", kalendarz.build, con, now)
    kal = step("kontrola kalibracji (nowa wersja modelu vs poprzednia)", calibration_check, con, now)
    problems = warnings = None
    if args.kursy:
        # tylko do pokazania w aplikacji: bez problems.txt (czerwony przebieg i mail są dla pełnych przebiegów)
        # i bez powiadomień (rano i wieczorem robi to pełny przebieg)
        problems, warnings = health.check(con, FAILED, now, current_season(now))
    elif not args.offline:
        problems, warnings = health.check(con, FAILED, now, current_season(now))
        step("kontrola lig", health.report, problems, warnings)
        # po kontroli lig, bo alarm o problemach z danymi też idzie na telefon
        if step("powiadomienia (ntfy)", notify.send, con, now, problems, None, notify.post, kal) is None:
            warnings.append("Nie udało się wysłać powiadomienia na telefon (spróbuję w następnej aktualizacji)")
    step("dashboard", dashboard.build, con, model, bt, now, problems, coupon_bt, warnings, stat, kal)
    if fetched == 0:
        sys.exit("Nie udało się pobrać żadnej ligi – sprawdź FOOTBALL_DATA_TOKEN i log powyżej.")


if __name__ == "__main__":
    main()
