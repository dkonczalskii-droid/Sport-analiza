"""Kursy polskich bukmacherów i Pinnacle z PropLine (https://prop-line.com), darmowy plan: 1000 zapytań dziennie.

Po co: wirtualny dziennik sprawdza na żywo, czy najlepszy kurs u POLSKIEGO bukmachera (STS, Fortuna, Superbet,
LV BET, Totalbet) bywa na tyle wyższy od uczciwej ceny Pinnacle, żeby przewaga przetrwała 12% podatku od stawki
(kurs PL × 0,88 > uczciwy kurs, czyli kurs PL o ≥ 13,6% wyżej). Weryfikacja źródeł 1.12.2026: PropLine ma te książki
i Pinnacle za darmo, ale BEZ Ekstraklasy (top ligi, Süper Lig, puchary UEFA). Historia kursów jest płatna (Hobby).

API jest zgodne z The Odds API: GET /v1/sports/{sport}/odds?markets=h2h&bookmakers=…&apiKey=…
Klucz: sekret PROPLINE_API_KEY w GitHub Actions; bez niego krok jest pomijany.

Regulamin PropLine zabrania publikowania danych jako zbioru, dlatego w bazie zostaje tylko ostatni odczyt przed
meczem (nadpisywany, bez historii) i nic z tego nie trafia surowo na stronę."""
import difflib
import time
from datetime import datetime, timedelta, timezone
from ..config import PROPLINE_API_KEY, iso
from ..http import session
from ..model import market_probs
from .schedules import _norm

API = "https://api.prop-line.com/v1"
OWN_BOOK = "sts"   # bukmacher właściciela: jego kurs pokazywany osobno w „Moim kuponie”
SECOND_BOOK = "fortuna_pl"   # drugi bukmacher pokazywany osobno (porównanie „Kursy PL vs uczciwe”)
PL_BOOKS = {"sts": "STS", "fortuna_pl": "Fortuna", "superbet_pl": "Superbet", "lvbet": "LV BET", "totalbet": "Totalbet"}
SHARP = "pinnacle"
# nasze kody rozgrywek -> klucze sportów (nazwy z The Odds API; PropLine traktuje je jak aliasy).
# Ekstraklasy PropLine na 9.12.2026 nie wymienia – zapytanie i tak idzie, a brak danych nie szkodzi.
SPORTS = {
    "PL": "soccer_epl", "PD": "soccer_spain_la_liga", "SA": "soccer_italy_serie_a",
    "BL1": "soccer_germany_bundesliga", "FL1": "soccer_france_ligue_one", "DED": "soccer_netherlands_eredivisie",
    "PPL": "soccer_portugal_primeira_liga", "ELC": "soccer_efl_champ", "T1": "soccer_turkey_super_league",
    "CL": "soccer_uefa_champs_league", "EL": "soccer_uefa_europa_league",
    "ECL": "soccer_uefa_europa_conference_league",
    "POL": "soccer_poland_ekstraklasa", "D2": "soccer_germany_bundesliga2",
}
# Zapasowe klucze, gdy pierwszy zwróci błąd HTTP. Alias The Odds API „soccer_efl_champ” w PropLine nie działa
# (od 2.12.2026 HTTPError, Championship bez kursów), własny klucz PropLine to „soccer_championship” (docs, 9.12.2026).
ALT_SPORTS = {"ELC": ("soccer_championship",), "POL": ("soccer_ekstraklasa",)}
# Nazwy z PropLine, których reguły w _same nie złapią -> nazwa jak w naszej bazie. Nowe kandydatki widać w logu kroku
# („niedopasowanych (np. …)”). Lista z przebiegów 9.12.2026; klucze i wartości są normalizowane jak nazwy (_norm).
_ALIASES = {
    "Rennes": "Stade Rennais", "Pafos": "Paphos",
    "Bilbao": "Athletic Club", "Nijmegen": "NEC", "Wolves": "Wolverhampton", "OFI Crete": "OFI Kreta",
    "Amed Sportif Faaliyetler": "Amedspor", "Erzurum BB": "Erzurumspor",
    "Istanbul Basaksehir": "Buyuksehyr", "Basaksehir": "Buyuksehyr",
    # przebiegi 14–15.12.2026
    "1. FC Cologne": "1. FC Köln", "FC Cologne": "1. FC Köln", "Cologne": "1. FC Köln",
    "St. Truidense VV": "Sint-Truiden", "St. Truidense": "Sint-Truiden", "Sint-Truidense VV": "Sint-Truiden",
}
ALIASES = {_norm(k): _norm(v) for k, v in _ALIASES.items()}
KICKOFF_TOLERANCE = timedelta(hours=3)   # godzina meczu w PropLine vs w naszej bazie
MIN_INTERVAL = 0.3                       # darmowy plan: 5 zapytań/s


def decimal(price):
    """Kurs dziesiętny; gdyby API zwróciło kurs amerykański (−115, +150), przeliczamy go."""
    if price is None:
        return None
    p = float(price)
    if p <= -100:
        return 1 + 100 / -p
    if p >= 100:
        return 1 + p / 100
    return p if p > 1 else None


def parse_event(ev):
    """Wydarzenie z API -> {"home", "away", "kickoff", "books": {klucz: [1, X, 2]}} (tylko pełne trójki 1X2)."""
    home, away = ev.get("home_team"), ev.get("away_team")
    books = {}
    for b in ev.get("bookmakers") or []:
        for m in b.get("markets") or []:
            if m.get("key") != "h2h":
                continue
            pr = {o.get("name"): decimal(o.get("price")) for o in m.get("outcomes") or []}
            trio = [pr.get(home), pr.get("Draw") or pr.get("draw") or pr.get("Tie"), pr.get(away)]
            if all(trio):
                books[b.get("key")] = trio
    try:
        kick = datetime.fromisoformat(ev["commence_time"].replace("Z", "+00:00"))
    except (KeyError, ValueError, AttributeError):
        kick = None
    return {"home": home, "away": away, "kickoff": kick, "books": books, "id": ev.get("id")}


def summarize(books):
    """Najlepszy kurs polskich bukmacherów na każdy wynik + uczciwe szanse z Pinnacle (bez marży)."""
    best, best_book = [None] * 3, [None] * 3
    for key, trio in books.items():
        if key not in PL_BOOKS:
            continue
        for k in range(3):
            if best[k] is None or trio[k] > best[k]:
                best[k], best_book[k] = trio[k], key
    fair = market_probs(books.get(SHARP)) if books.get(SHARP) else None
    n = sum(1 for k in books if k in PL_BOOKS)
    return {"best": best if all(best) else None, "book": best_book, "fair": fair, "n_books": n,
            "sts": books.get(OWN_BOOK), "fortuna": books.get(SECOND_BOOK), "plfair": consensus([t for k, t in books.items() if k in PL_BOOKS])}


def consensus(trios):
    """Uczciwe szanse z kursów polskich bukmacherów: średnia szans bez marży (każdy bukmacher osobno), znormalizowana.
    Zapas do prognozy łączonej, gdy Pinnacle nie wystawił meczu: świeży kurs nawet „miękkiego” bukmachera jest
    lepszy niż średnia rynku sprzed kilku dni (archiwum 20 tys. meczów, 9.12.2026: Bet365 na zamknięciu vs średnia
    „pre” −0,0022 log-loss, 95% −0,0033…−0,0010)."""
    probs = [p for p in (market_probs(t) for t in trios) if p]
    if not probs:
        return None
    avg = [sum(p[k] for p in probs) / len(probs) for k in range(3)]
    s = sum(avg)
    return [x / s for x in avg]


def _same(ext, names):
    """Czy nazwa z PropLine pasuje do drużyny (nazwa albo skrót z bazy)."""
    e = _norm(ext)
    if not e:
        return False
    e = ALIASES.get(e, e)
    for n in names:
        k = _norm(n)
        if not k:
            continue
        if k == e or (len(k) >= 4 and (k in e or e in k)):
            return True
        # krótkie nazwy (PSV, AZ, NEC) jako osobne słowo: „PSV” ~ „PSV Eindhoven”; mecz i tak musi zgadzać się
        # ligą, godziną (±3 h) i drugą drużyną
        short, long_ = (k, e) if len(k) <= len(e) else (e, k)
        if 2 <= len(short) <= 3 and " " not in short and short in long_.split():
            return True
        if difflib.SequenceMatcher(None, k, e).ratio() >= 0.8:
            return True
        if {w for w in k.split() if len(w) >= 5} & {w for w in e.split() if len(w) >= 5}:
            return True
    return False


def match_event(con, code, ev):
    """Id meczu w bazie dla wydarzenia z PropLine: ta sama liga, start ±3 h, obie drużyny pasują; inaczej None."""
    if not ev["kickoff"]:
        return None
    rows = con.execute("""SELECT m.id, h.name hn, h.short_name hs, a.name an, a.short_name as_
                          FROM matches m JOIN teams h ON h.id=m.home_id JOIN teams a ON a.id=m.away_id
                          WHERE m.competition=? AND m.utc_date BETWEEN ? AND ?""",
                       (code, iso(ev["kickoff"] - KICKOFF_TOLERANCE), iso(ev["kickoff"] + KICKOFF_TOLERANCE))).fetchall()
    hits = [r["id"] for r in rows if _same(ev["home"], (r["hn"], r["hs"])) and _same(ev["away"], (r["an"], r["as_"]))]
    return hits[0] if len(hits) == 1 else None


def fetch(con, now=None, get=None):
    """Ostatni odczyt kursów przed meczem do tabeli pl_odds (nadpisywany, aż mecz się zacznie).
    `get(url, params)` -> lista wydarzeń; podmieniane w testach."""
    if not PROPLINE_API_KEY and get is None:
        return "brak sekretu PROPLINE_API_KEY – pomijam (zob. instrukcję w PR)"
    now = now or datetime.now(timezone.utc)
    get = get or _get
    stamp = now.isoformat(timespec="seconds")
    params = {"markets": "h2h", "oddsFormat": "decimal", "bookmakers": ",".join([*PL_BOOKS, SHARP])}
    saved = unmatched = calls = 0
    empty, missed = [], []
    for code, first in SPORTS.items():
        events = err = None
        for sport in (first, *ALT_SPORTS.get(code, ())):
            try:
                events = get(f"{API}/sports/{sport}/odds", params) or []
                break
            except Exception as e:   # nieznany klucz sportu albo chwilowy błąd jednej ligi nie psuje reszty
                err = e
        if events is None:
            empty.append(f"{code} ({err.__class__.__name__})")
            continue
        calls += 1
        n_here = 0
        for raw in events:
            ev = parse_event(raw)
            if not ev["kickoff"] or ev["kickoff"] <= now:
                continue      # tylko kursy sprzed meczu
            mid = match_event(con, code, ev)
            if mid is None:
                unmatched += 1
                if len(missed) < 12:
                    missed.append(f"{code} {ev['home']} – {ev['away']}")
                continue
            s = summarize(ev["books"])
            if not s["best"] and not s["fair"]:
                continue
            b, f, bk = s["best"] or [None] * 3, s["fair"] or [None] * 3, s["book"]
            # fair_at = chwila odczytu Pinnacle; gdy w tym odczycie go nie ma, zostaje poprzedni (COALESCE) wraz
            # ze swoją, starszą datą – wiek liczy się od fair_at, nie od updated_at
            con.execute("""INSERT INTO pl_odds (match_id, first_seen, updated_at, kickoff, n_books,
                               pl_h, pl_d, pl_a, book_h, book_d, book_a, fair_h, fair_d, fair_a, sts_h, sts_d, sts_a,
                               sport, event_id, fair_at, plf_h, plf_d, plf_a, fortuna_h, fortuna_d, fortuna_a)
                           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                           ON CONFLICT(match_id) DO UPDATE SET updated_at=excluded.updated_at, kickoff=excluded.kickoff,
                               n_books=excluded.n_books, pl_h=excluded.pl_h, pl_d=excluded.pl_d, pl_a=excluded.pl_a,
                               book_h=excluded.book_h, book_d=excluded.book_d, book_a=excluded.book_a,
                               sts_h=excluded.sts_h, sts_d=excluded.sts_d, sts_a=excluded.sts_a,
                               sport=excluded.sport, event_id=COALESCE(excluded.event_id, pl_odds.event_id),
                               fair_h=COALESCE(excluded.fair_h, pl_odds.fair_h), fair_d=COALESCE(excluded.fair_d, pl_odds.fair_d),
                               fair_a=COALESCE(excluded.fair_a, pl_odds.fair_a),
                               fair_at=CASE WHEN excluded.fair_h IS NOT NULL THEN excluded.fair_at ELSE pl_odds.fair_at END,
                               plf_h=excluded.plf_h, plf_d=excluded.plf_d, plf_a=excluded.plf_a,
                               fortuna_h=excluded.fortuna_h, fortuna_d=excluded.fortuna_d, fortuna_a=excluded.fortuna_a""",
                        (mid, stamp, stamp, iso(ev["kickoff"]), s["n_books"], *b, *bk, *f, *(s["sts"] or [None] * 3),
                         sport, ev["id"], stamp if s["fair"] else None, *(s["plfair"] or [None] * 3),
                         *(s["fortuna"] or [None] * 3)))
            saved += 1
            n_here += 1
        if not n_here:
            empty.append(code)
    con.commit()
    if not calls:
        raise RuntimeError("PropLine nie odpowiedział dla żadnej ligi (zły klucz albo limit?): " + ", ".join(empty))
    msg = f"{saved} meczów z kursami PL/Pinnacle ({calls} zapytań), {unmatched} niedopasowanych"
    if missed:   # nazwy do ewentualnych wyjątków w ALIASES (to nie kursy, więc można je pokazać w logu)
        msg += " (np. " + "; ".join(missed) + ")"
    return msg + (f"; bez danych: {', '.join(empty)}" if empty else "")


_last = [0.0]


def _get(url, params):
    wait = _last[0] + MIN_INTERVAL - time.monotonic()
    if wait > 0:
        time.sleep(wait)
    r = session.get(url, params={**params, "apiKey": PROPLINE_API_KEY}, timeout=30)
    _last[0] = time.monotonic()
    r.raise_for_status()
    return r.json()


def latest(con):
    """{id meczu: {"best", "book", "fair", "n_books", "updated_at", "kickoff"}} z tabeli pl_odds.
    Dla rozegranych meczów to ostatni odczyt przed startem (przybliżenie kursu zamknięcia)."""
    out = {}
    for r in con.execute("SELECT * FROM pl_odds"):
        best = [r["pl_h"], r["pl_d"], r["pl_a"]]
        fair = [r["fair_h"], r["fair_d"], r["fair_a"]]
        keys = r.keys()
        plf = [r["plf_h"], r["plf_d"], r["plf_a"]] if "plf_h" in keys else [None] * 3
        out[r["match_id"]] = {"best": best if all(best) else None, "book": [r["book_h"], r["book_d"], r["book_a"]],
                              "fair": fair if all(fair) else None, "n_books": r["n_books"],
                              "fair_at": r["fair_at"] if "fair_at" in keys else None,
                              "plfair": plf if all(plf) else None,
                              "sts": [r["sts_h"], r["sts_d"], r["sts_a"]] if r["sts_h"] and r["sts_d"] and r["sts_a"] else None,
                              "fortuna": [r["fortuna_h"], r["fortuna_d"], r["fortuna_a"]]
                              if "fortuna_h" in keys and r["fortuna_h"] and r["fortuna_d"] and r["fortuna_a"] else None,
                              "updated_at": r["updated_at"], "kickoff": r["kickoff"]}
    return out
