"""Rynki dodatkowe z PropLine (od 5.12.2026): gole Over/Under (różne linie), obie strzelą (BTTS), podwójna szansa,
rzuty rożne i kartki. Do „Mojego kuponu” i porównania prognozy z uczciwą ceną Pinnacle.

Skąd i ile: te rynki są tylko w zapytaniu o jedno wydarzenie (GET /v1/sports/{sport}/events/{id}/odds?markets=…),
czyli 1 zapytanie na mecz. Id wydarzenia zapisuje `propline.fetch` (pl_odds.event_id). Pytamy tylko o mecze, które
zaczynają się w ciągu `HOURS` godzin (rożne bukmacherzy wystawiają średnio ok. 2,8 dnia, kartki ok. 1 dzień przed
meczem), najwyżej `MAX_CALLS` zapytań na przebieg – przy 2 przebiegach dziennie zostaje zapas w darmowym limicie 1000.

Kto ma jakie rynki (strony PropLine, 5.12.2026): rożne i kartki – Pinnacle i bukmacherzy zagraniczni, polscy (STS,
Fortuna, Superbet) NIE; gole O/U i BTTS – także polscy. Gdy PropLine nie zna któregoś klucza rynku (błąd 4xx), zapytanie
jest powtarzane bez niego, a rynek pomijany do końca przebiegu.

Kartki u bukmacherów to zwykle żółte + czerwone, a nasza prognoza i rozliczenie liczą tylko żółte (pliki
football-data.co.uk) – różnica zwykle 0–1 kartki, opisana w aplikacji.

Jak w propline.py: w bazie tylko ostatni odczyt przed meczem (nadpisywany), bez historii (regulamin PropLine)."""
from datetime import datetime, timedelta, timezone
from ..config import PROPLINE_API_KEY, iso
from ..model import market_probs2
from . import propline

# nasz rynek -> klucz PropLine
KEYS = {"gole": "totals", "btts": "both_teams_to_score", "dc": "double_chance",
        "rozne": "total_corners", "kartki": "total_cards"}
HOURS = 60
MAX_CALLS = 250


def _side_ou(name):
    n = (name or "").strip().lower()
    return 0 if n.startswith("over") else 1 if n.startswith("under") else None


def _side_btts(name):
    n = (name or "").strip().lower()
    return 0 if n in ("yes", "tak") else 1 if n in ("no", "nie") else None


def _side_dc(name, home, away):
    """1X = 0, 12 = 1, X2 = 2; nazwy bywają „1X”, „Home/Draw” albo „Arsenal or Draw”."""
    n = (name or "").strip().lower()
    lit = {"1x": 0, "12": 1, "x2": 2, "home/draw": 0, "home/away": 1, "draw/away": 2,
           "home or draw": 0, "home or away": 1, "draw or away": 2}
    if n in lit:
        return lit[n]
    h, a = (home or "").lower(), (away or "").lower()
    has_h, has_a, has_d = bool(h) and h in n, bool(a) and a in n, ("draw" in n or "remis" in n)
    if has_h and has_d and not has_a:
        return 0
    if has_h and has_a:
        return 1
    if has_a and has_d:
        return 2
    return None


# Spójność kursów jednego bukmachera (5.12.2026: pierwszy przebieg dał w „totals” wymieszane warianty – np. Over 0,5
# po 1,41 i Under 0,5 po 20 u tego samego bukmachera, co nie może być jednym rynkiem). Para Over/Under (tak/nie) musi mieć
# marżę 1/o + 1/u w MARGIN2, trójka podwójnej szansy 1/1X + 1/12 + 1/X2 w MARGIN3 (uczciwie = 2); inaczej książka odpada.
MARGIN2 = (0.995, 1.15)
MARGIN3 = (1.98, 2.35)


def parse(ev, diag=None):
    """Wydarzenie z rynkami -> {(rynek, linia, strona): {bukmacher: kurs}}; linia 0 dla BTTS i podwójnej szansy.
    Pomijane: wyniki z opisem (np. gole jednej drużyny, połowa – `description`), kilka różnych kursów na ten sam wynik
    u jednego bukmachera i pary/trójki o niemożliwej marży. `diag` (słownik) zbiera liczniki do logu przebiegu."""
    home, away = ev.get("home_team"), ev.get("away_team")
    rev = {v: k for k, v in KEYS.items()}
    raw = {}   # (rynek, linia, strona, bukmacher) -> {kursy}
    dg = diag if diag is not None else {}
    for b in ev.get("bookmakers") or []:
        for m in b.get("markets") or []:
            mk = rev.get(m.get("key"))
            if not mk:
                continue
            for o in m.get("outcomes") or []:
                price = propline.decimal(o.get("price"))
                if not price:
                    continue
                if o.get("description"):
                    dg["opis"] = dg.get("opis", 0) + 1
                    continue
                if mk in ("gole", "rozne", "kartki"):
                    side, point = _side_ou(o.get("name")), o.get("point")
                    if side is None or point is None:
                        continue
                    line = float(point)
                elif mk == "btts":
                    side, line = _side_btts(o.get("name")), 0.0
                else:
                    side, line = _side_dc(o.get("name"), home, away), 0.0
                if side is not None:
                    raw.setdefault((mk, line, side, b.get("key")), set()).add(round(price, 3))
    one = {}
    for (mk, line, side, bk), ps in raw.items():
        if len(ps) == 1:
            one[(mk, line, side, bk)] = next(iter(ps))
        else:
            dg["sprzeczne"] = dg.get("sprzeczne", 0) + 1
    out = {}
    for (mk, line, side, bk), price in one.items():
        if mk == "dc":
            trio = [one.get((mk, line, s, bk)) for s in range(3)]
            ok = all(trio) and MARGIN3[0] <= sum(1 / x for x in trio) <= MARGIN3[1]
        else:
            o, u = one.get((mk, line, 0, bk)), one.get((mk, line, 1, bk))
            ok = bool(o and u) and MARGIN2[0] <= 1 / o + 1 / u <= MARGIN2[1]
        if ok:
            out.setdefault((mk, line, side), {})[bk] = price
        else:
            dg["odrzucone"] = dg.get("odrzucone", 0) + 1
    return _consensus(out, dg)


AGREE = 0.08   # bukmacherzy na tej samej linii: szansa Over (bez marży) nie może różnić się od mediany o więcej


def _consensus(out, dg):
    """Zgodność między bukmacherami (od 6.12.2026). Nawet spójna para Over/Under bywa z innego wariantu (np. Pinnacle
    Under 0,5 po 2–4 = 1. połowa, a nie mecz), więc dla każdej linii liczymy szansę Over bez marży u każdego bukmachera:
    przy ≥ 3 bukmacherach odpada ten, kto odbiega od mediany o > AGREE; przy 2 rozbieżnych – obaj (nie wiadomo, kto ma rację).
    Podwójna szansa: to samo dla 1X."""
    groups = {}
    for (mk, line, side), books in out.items():
        if side == 0:
            groups.setdefault((mk, line), set()).update(books)
    for (mk, line), books in groups.items():
        p = {}
        for bk in books:
            if mk == "dc":
                trio = [out.get((mk, line, s), {}).get(bk) for s in range(3)]
                if all(trio):
                    inv = [1 / x for x in trio]
                    p[bk] = inv[0] / sum(inv) * 2
            else:
                o, u = out.get((mk, line, 0), {}).get(bk), out.get((mk, line, 1), {}).get(bk)
                if o and u:
                    p[bk] = market_probs2([o, u])[0]
        if len(p) < 2:
            continue
        vals = sorted(p.values())
        n = len(vals)
        med = vals[n // 2] if n % 2 else (vals[n // 2 - 1] + vals[n // 2]) / 2
        bad = [bk for bk, x in p.items() if abs(x - med) > AGREE] if n >= 3 else (list(p) if vals[-1] - vals[0] > AGREE else [])
        for bk in bad:
            for side in range(3 if mk == "dc" else 2):
                out.get((mk, line, side), {}).pop(bk, None)
            dg["niezgodne"] = dg.get("niezgodne", 0) + 1
    return {k: v for k, v in out.items() if v}


def summarize(prices):
    """{(rynek, linia, strona): {bukmacher: kurs}} -> wiersze z najlepszym kursem PL, STS i Pinnacle bez marży."""
    rows = {}
    for (mk, line, side), books in prices.items():
        pl = {k: v for k, v in books.items() if k in propline.PL_BOOKS}
        best = max(pl, key=pl.get) if pl else None
        rows[(mk, line, side)] = {"pl": pl.get(best), "book": best, "sts": books.get(propline.OWN_BOOK),
                                  "pin": books.get(propline.SHARP), "fair": None}
    # uczciwa szansa: Pinnacle bez marży z kompletu stron tej samej linii (2 dla O/U i BTTS; podwójna szansa – niżej)
    for (mk, line, side), r in rows.items():
        if mk == "dc" or not r["pin"] or side != 0:
            continue
        other = rows.get((mk, line, 1))
        if other and other["pin"]:
            p = market_probs2([r["pin"], other["pin"]])
            r["fair"], other["fair"] = p[0], p[1]
    return rows


def dc_fair(fair_1x2):
    """Podwójna szansa z uczciwego 1X2 Pinnacle (pewniejsze niż zdejmowanie marży z rynku, którego wyniki się nakładają)."""
    if not fair_1x2:
        return None
    h, d, a = fair_1x2
    return [h + d, h + a, d + a]


def fetch(con, now=None, get=None):
    """Rynki dodatkowe dla meczów z najbliższych `HOURS` godzin (tabela pl_props, ostatni odczyt)."""
    if not PROPLINE_API_KEY and get is None:
        return "brak sekretu PROPLINE_API_KEY – pomijam"
    now = now or datetime.now(timezone.utc)
    get = get or propline._get
    stamp = now.isoformat(timespec="seconds")
    todo = con.execute("""SELECT p.match_id, p.sport, p.event_id, p.fair_h, p.fair_d, p.fair_a FROM pl_odds p
                          JOIN matches m ON m.id = p.match_id
                          WHERE p.event_id IS NOT NULL AND m.status IN ('SCHEDULED','TIMED')
                            AND m.utc_date > ? AND m.utc_date <= ?
                          ORDER BY m.utc_date LIMIT ?""",
                       (iso(now), iso(now + timedelta(hours=HOURS)), MAX_CALLS)).fetchall()
    if not todo:
        return "brak meczów z wydarzeniem PropLine w najbliższych godzinach"
    markets = list(KEYS.values())
    books = ",".join([*propline.PL_BOOKS, propline.SHARP])
    calls = saved = errors = 0
    dropped, probed = [], False
    diag = {}

    def call(r, mks):
        nonlocal calls
        calls += 1
        return get(f"{propline.API}/sports/{r['sport']}/events/{r['event_id']}/odds",
                   {"markets": ",".join(mks), "oddsFormat": "decimal", "bookmakers": books})

    for r in todo:
        if not markets:
            break
        try:
            ev = call(r, markets)
        except Exception as e:
            ev = None
            if _status(e) in (400, 422) and not probed and len(markets) > 1:
                probed = True   # raz na przebieg: który klucz rynku PropLine odrzuca?
                for mk in list(markets):
                    try:
                        call(r, [mk])
                    except Exception as e2:
                        if _status(e2) in (400, 422):
                            markets.remove(mk)
                            dropped.append(mk)
                if dropped and markets:
                    try:
                        ev = call(r, markets)
                    except Exception:
                        ev = None
            if ev is None:
                errors += 1
                continue
        if isinstance(ev, list):   # gdyby API oddało listę z jednym wydarzeniem
            ev = ev[0] if ev else None
        if not ev or not isinstance(ev, dict):
            continue
        rows = summarize(parse(ev, diag))
        # komplet z tego odczytu zastępuje poprzedni (linie, których już nie ma albo nie przeszły sprawdzenia, znikają)
        con.execute("DELETE FROM pl_props WHERE match_id=?", (r["match_id"],))
        dc = dc_fair([r["fair_h"], r["fair_d"], r["fair_a"]] if r["fair_h"] else None)
        for (mk, line, side), x in rows.items():
            if mk == "dc" and dc:
                x["fair"] = dc[side]
            con.execute("""INSERT OR REPLACE INTO pl_props (match_id, market, line, side, updated_at, pl, book, sts, pin, fair)
                           VALUES (?,?,?,?,?,?,?,?,?,?)""",
                        (r["match_id"], mk, line, side, stamp, x["pl"], x["book"], x["sts"], x["pin"], x["fair"]))
        saved += 1 if rows else 0
    con.commit()
    if errors and errors == len(todo):
        raise RuntimeError(f"PropLine nie oddał rynków dodatkowych dla żadnego meczu ({calls} zapytań)")
    msg = f"{saved} z {len(todo)} meczów z rynkami dodatkowymi ({calls} zapytań)"
    if diag:   # ile kursów odpadło przy sprawdzaniu spójności (do oceny w logu Actions)
        msg += "; pominięte kursy: " + ", ".join(f"{k} {v}" for k, v in sorted(diag.items()))
    return msg + (f"; PropLine nie zna rynków: {', '.join(dropped)}" if dropped else "")


def _status(e):
    return getattr(getattr(e, "response", None), "status_code", None)


def latest(con, now, max_age_h=36):
    """{id meczu: {rynek: [[linia, strona, kurs PL, bukmacher, kurs STS, kurs Pinnacle, uczciwa szansa], …]}}
    tylko z odczytów nie starszych niż max_age_h godzin (dla aplikacji)."""
    out = {}
    since = (now - timedelta(hours=max_age_h)).isoformat(timespec="seconds")
    for r in con.execute("SELECT * FROM pl_props WHERE updated_at >= ? ORDER BY match_id, market, line, side", (since,)):
        out.setdefault(r["match_id"], {}).setdefault(r["market"], []).append(
            [r["line"], r["side"], r["pl"], propline.PL_BOOKS.get(r["book"], r["book"]) if r["book"] else None,
             r["sts"], r["pin"], round(r["fair"], 4) if r["fair"] is not None else None])
    return out
