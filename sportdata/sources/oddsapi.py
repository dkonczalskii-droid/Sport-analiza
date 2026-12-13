"""Kursy na mecze pucharowe (LM, LE, LK) z The Odds API (https://the-odds-api.com), darmowy plan Starter: 500 kredytów
na miesiąc. Zapas dla PropLine, który części meczów pucharowych w ogóle nie zwraca.

Po co: test 11.12.2026 – ok. 1/3 meczów LE/LK/LM z 1–12.12 nie miała żadnego kursu w PropLine (to nie błąd nazw: log
pokazywał 1 niedopasowany mecz), a bez kursu puchary dostają sam model goli. Przeskalowanie sił z kursów lig na puchary
nic nie dało (495 meczów, −0,004 ± 0,008 log-loss), więc jedyna droga to kursy.

Co robimy: 1 zapytanie na rozgrywki (region „eu”, rynek h2h = 1 kredyt), tylko w pełnych przebiegach (2× dziennie) i tylko
gdy w ciągu `DAYS` dni jest mecz tych rozgrywek bez świeżego Pinnacle – najwyżej ok. 6 kredytów dziennie, ok. 180 na miesiąc.
- Pinnacle w odpowiedzi → uczciwe szanse w pl_odds.fair_* (jak z PropLine; rynek „pinnacle” w prognozie łączonej i value).
- Bez Pinnacle → średnia szans bez marży wszystkich bukmacherów (propline.consensus) w pl_odds.plf_*, tylko gdy PropLine nie
  dał meczu kursów polskich bukmacherów (rynek „pl” = świeże kursy bukmacherów; bez value, value wymaga Pinnacle).
Kursów polskich bukmacherów (pl_*) nie ruszamy – The Odds API ich nie ma (sprawdzone 5.12.2026).
Jak PropLine: tylko ostatni odczyt przed meczem (nadpisywany), nic surowego na stronie.
Klucz: sekret ODDS_API_KEY w GitHub Actions; bez niego krok jest pomijany."""
import time
from datetime import timedelta
from ..config import ODDS_API_KEY, iso
from ..http import session
from ..model import market_probs, PINNACLE_MAX_AGE_H, _dt
from . import propline

API = "https://api.the-odds-api.com/v4"
SPORTS = {"CL": "soccer_uefa_champs_league", "EL": "soccer_uefa_europa_league",
          "ECL": "soccer_uefa_europa_conference_league"}
DAYS = 3            # pytamy tylko, gdy mecz tych rozgrywek jest w ciągu tylu dni
MIN_LEFT = 20       # zapas kredytów: poniżej tego nie pytamy (licznik z nagłówka x-requests-remaining)


def _needs(con, code, now, pl):
    """Czy w ciągu DAYS dni jest mecz rozgrywek bez świeżego (≤ 36 h) Pinnacle."""
    rows = con.execute("""SELECT id FROM matches WHERE competition=? AND status IN ('SCHEDULED','TIMED')
                          AND utc_date > ? AND utc_date < ?""",
                       (code, iso(now), iso(now + timedelta(days=DAYS)))).fetchall()
    for r in rows:
        e = pl.get(r["id"]) or {}
        at = e.get("fair_at") or e.get("updated_at")
        if not (e.get("fair") and at and (now - _dt(at)).total_seconds() / 3600 <= PINNACLE_MAX_AGE_H):
            return True
    return False


def fetch(con, now, get=None):
    """`get(url, params)` -> (lista wydarzeń, pozostałe kredyty albo None); podmieniane w testach."""
    if not ODDS_API_KEY and get is None:
        return "brak sekretu ODDS_API_KEY – pomijam (instrukcja w PR)"
    get = get or _get
    stamp = now.isoformat(timespec="seconds")
    pl = propline.latest(con)
    pin = cons = calls = 0
    left, skipped, missed = None, [], []
    for code, sport in SPORTS.items():
        if not _needs(con, code, now, pl):
            skipped.append(code)
            continue
        if left is not None and left < MIN_LEFT:
            skipped.append(f"{code} (mało kredytów)")
            continue
        events, left = get(f"{API}/sports/{sport}/odds",
                           {"regions": "eu", "markets": "h2h", "oddsFormat": "decimal"})
        calls += 1
        for raw in events or []:
            ev = propline.parse_event(raw)
            if not ev["kickoff"] or ev["kickoff"] <= now:
                continue
            mid = propline.match_event(con, code, ev)
            if mid is None:
                if len(missed) < 8:
                    missed.append(f"{code} {ev['home']} – {ev['away']}")
                continue
            books = ev["books"]
            fair = market_probs(books[propline.SHARP]) if books.get(propline.SHARP) else None
            mix = None if fair else propline.consensus(list(books.values()))
            if not fair and not mix:
                continue
            con.execute("""INSERT INTO pl_odds (match_id, first_seen, updated_at, kickoff, n_books, sport, event_id)
                           VALUES (?,?,?,?,0,?,NULL) ON CONFLICT(match_id) DO NOTHING""",
                        (mid, stamp, stamp, iso(ev["kickoff"]), sport))
            if fair:
                con.execute("UPDATE pl_odds SET fair_h=?, fair_d=?, fair_a=?, fair_at=? WHERE match_id=?",
                            (*fair, stamp, mid))
                pin += 1
            else:
                # tylko gdy PropLine nie dał kursów polskich bukmacherów (ich świeżość liczy się od updated_at)
                cur = con.execute("""UPDATE pl_odds SET plf_h=?, plf_d=?, plf_a=?, updated_at=? WHERE match_id=?
                                     AND pl_h IS NULL""", (*mix, stamp, mid))
                cons += cur.rowcount
    con.commit()
    msg = f"{calls} zapytań: Pinnacle w {pin} meczach, średnia bukmacherów w {cons}"
    if left is not None:
        msg += f"; zostało {left} kredytów w tym miesiącu"
    if skipped:
        msg += f"; pominięte: {', '.join(skipped)}"
    return msg + (f"; niedopasowane (np. {'; '.join(missed)})" if missed else "")


_last = [0.0]


def _get(url, params):
    wait = _last[0] + 1.0 - time.monotonic()
    if wait > 0:
        time.sleep(wait)
    r = session.get(url, params={**params, "apiKey": ODDS_API_KEY}, timeout=30)
    _last[0] = time.monotonic()
    r.raise_for_status()
    left = r.headers.get("x-requests-remaining")
    try:
        left = int(float(left)) if left is not None else None
    except ValueError:
        left = None
    return r.json(), left
