"""Pełny terminarz sezonu (i szybsze wyniki) dla lig z football-data.co.uk, które same mają tylko najbliższą kolejkę.
W data/leagues.json liga dostaje pole "terminarz", np. {"openligadb": "bl2"}, {"fixturedownload": "super-lig"}
albo {"thesportsdb": 4422}.

- OpenLigaDB (https://www.openligadb.de): otwarte API, licencja ODbL, ligi niemieckie, wyniki na bieżąco.
- Fixture Download (https://fixturedownload.com): darmowe pliki JSON z całym sezonem (aktualizacja raz dziennie).
- TheSportsDB (https://www.thesportsdb.com): darmowy klucz „123” (użytek prywatny/testowy, limit 30 zapytań/min).
  Na darmowym kluczu cały sezon jest ucięty do 15 meczów, ale pojedyncza kolejka (eventsround) przychodzi w całości,
  więc bierzemy kolejki wokół najbliższego meczu ligi. Jedyne darmowe źródło pełnej kolejki Ekstraklasy (id 4422).

Nazwy klubów różnią się między źródłami ("SpVgg Greuther Fürth" vs "Greuther Furth"), więc dopasowujemy je
do drużyn, które football-data.co.uk ma już w bazie dla tej ligi; id meczu jest takie samo jak w football_data_csv,
żeby wynik z CSV trafił w ten sam wiersz co zapowiedź i zapisana prognoza."""
import difflib
import re
import unicodedata
from datetime import datetime, timezone
from ..config import LEAGUES
from ..http import get_json
from .football_data_csv import match_id, team_id

# dopasowania, których nie da się zgadnąć z pisowni: nazwa w terminarzu -> nazwa w football-data.co.uk
ALIASES = {
    "istanbul basaksehir": "Buyuksehyr",
    "basaksehir": "Buyuksehyr",
}
_STOP = r"\b(fc|sc|sv|cf|ac|as|vfl|vfb|tsv|spvgg|bsc|dsc|ssv|fsv|1|98|96|04|05|1846|1899|spor|kulubu|sk|fk|ks)\b"


def _norm(name):
    # „ł” nie rozkłada się w NFKD (zniknęłoby: „Wisła” -> „wisa”), więc zamieniamy je ręcznie
    s = (name or "").replace("ł", "l").replace("Ł", "L")
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode().lower()
    s = re.sub(r"[^a-z0-9]+", " ", s)
    s = re.sub(_STOP, " ", s)
    return re.sub(r"\s+", " ", s).strip()


def match_names(names, known):
    """{nazwa ze źródła: nazwa z bazy}. Kolejno: alias, ta sama nazwa, zawieranie, podobieństwo,
    a na końcu jedyna pozostała para. Niedopasowane nazwy nie trafiają do wyniku."""
    known_n = {_norm(k): k for k in known}
    out, free = {}, set(known)
    for name in sorted(set(names), key=lambda n: -len(n)):
        n = _norm(name)
        alias = ALIASES.get(n)
        hit = alias if alias in free else known_n.get(n) if known_n.get(n) in free else None
        if not hit:
            cands = [k for k in free if _norm(k) and n and (_norm(k) in n or n in _norm(k))]
            hit = cands[0] if len(cands) == 1 else None
        if not hit:
            best = difflib.get_close_matches(n, [_norm(k) for k in free], n=1, cutoff=0.75)
            hit = known_n.get(best[0]) if best else None
        if hit:
            out[name] = hit
            free.discard(hit)
    rest = sorted(set(names) - set(out))
    if len(rest) == 1 and len(free) == 1:
        out[rest[0]] = free.pop()
    return out


def _openligadb(shortcut, season):
    rows = get_json(f"https://api.openligadb.de/getmatchdata/{shortcut}/{season}",
                    rate_key="openligadb", min_interval=1.0) or []
    out = []
    for m in rows:
        t1, t2 = m.get("team1") or {}, m.get("team2") or {}
        final = [r for r in m.get("matchResults") or [] if r.get("resultTypeID") == 2]
        half = [r for r in m.get("matchResults") or [] if r.get("resultTypeID") == 1]
        done = bool(m.get("matchIsFinished")) and bool(final)
        out.append({
            "utc": (m.get("matchDateTimeUTC") or "")[:19] + "Z",
            "home": t1.get("teamName") or t1.get("shortName"), "away": t2.get("teamName") or t2.get("shortName"),
            "hg": final[0]["pointsTeam1"] if done else None, "ag": final[0]["pointsTeam2"] if done else None,
            "ht": (half[0]["pointsTeam1"], half[0]["pointsTeam2"]) if done and half else (None, None),
            "matchday": (m.get("group") or {}).get("groupOrderID"), "venue": None,
        })
    return out


def _fixturedownload(slug, season):
    rows = get_json(f"https://fixturedownload.com/feed/json/{slug}-{season}",
                    rate_key="fixturedownload", min_interval=2.0) or []
    return [{
        "utc": (m.get("DateUtc") or "").replace(" ", "T"),
        "home": m.get("HomeTeam"), "away": m.get("AwayTeam"),
        "hg": m.get("HomeTeamScore"), "ag": m.get("AwayTeamScore"), "ht": (None, None),
        "matchday": m.get("RoundNumber"), "venue": m.get("Location"),
    } for m in rows]


TSDB = "https://www.thesportsdb.com/api/v1/json/123"  # darmowy klucz publiczny TheSportsDB
TSDB_DONE = {"FT", "AET", "PEN", "AP", "Match Finished"}


def _thesportsdb(league_id, season):
    """Poprzednia kolejka (świeże wyniki), bieżąca i 4 następne. Numer bieżącej z najbliższego meczu ligi."""
    s = f"{season}-{season + 1}"
    get = lambda path, **p: get_json(f"{TSDB}/{path}", params=p, rate_key="thesportsdb", min_interval=2.5) or {}
    nxt = get("eventsnextleague.php", id=league_id).get("events") or []
    rounds = [int(e["intRound"]) for e in nxt if str(e.get("intRound") or "").isdigit() and e.get("strSeason") == s]
    if not rounds:
        raise RuntimeError(f"TheSportsDB nie zna najbliższego meczu ligi {league_id} w sezonie {s}")
    out = []
    for rnd in range(max(1, min(rounds) - 1), min(rounds) + 5):
        for e in get("eventsround.php", id=league_id, r=rnd, s=s).get("events") or []:
            if (e.get("strPostponed") or "").lower() == "yes":
                continue
            done = e.get("strStatus") in TSDB_DONE and e.get("intHomeScore") not in (None, "") \
                and e.get("intAwayScore") not in (None, "")
            out.append({
                "utc": (e.get("strTimestamp") or "")[:19] + "Z",
                "home": e.get("strHomeTeam"), "away": e.get("strAwayTeam"),
                "hg": int(e["intHomeScore"]) if done else None, "ag": int(e["intAwayScore"]) if done else None,
                "ht": (None, None), "matchday": rnd, "venue": e.get("strVenue") or None,
            })
    return out


FETCHERS = {"openligadb": _openligadb, "fixturedownload": _fixturedownload, "thesportsdb": _thesportsdb}


def fetch_schedule(con, code, season):
    """Cały sezon ligi: zapowiedzi + wyniki. Zwraca liczbę zapisanych meczów."""
    (kind, key), = LEAGUES[code]["terminarz"].items()
    rows = [r for r in FETCHERS[kind](key, season) if r["home"] and r["away"] and len(r["utc"]) == 20]
    country = LEAGUES[code]["country"]
    known = {r["name"] for r in con.execute(
        """SELECT DISTINCT t.name FROM matches m JOIN teams t ON t.id IN (m.home_id, m.away_id)
           WHERE m.competition=? AND m.season=?""", (code, season))}
    if not known:
        raise RuntimeError(f"brak drużyn {code} z football-data.co.uk w sezonie {season} – nie ma do czego dopasować")
    names = match_names([r["home"] for r in rows] + [r["away"] for r in rows], known)
    missing = sorted({n for r in rows for n in (r["home"], r["away"]) if n not in names})
    if missing:
        print(f"  {code}: nie dopasowano drużyn {missing} – ich mecze pominięte (dopisz do ALIASES w schedules.py)")

    now = datetime.now(timezone.utc)
    stamp = now.isoformat(timespec="seconds")
    con.execute("DELETE FROM matches WHERE competition=? AND status!='FINISHED'", (code,))
    n = 0
    for r in rows:
        if r["home"] not in names or r["away"] not in names:
            continue
        home, away = names[r["home"]], names[r["away"]]
        h_id, a_id = team_id(country, home), team_id(country, away)
        done = r["hg"] is not None and r["ag"] is not None
        if not done and r["utc"] < now.strftime("%Y-%m-%dT%H:%M:%SZ"):
            continue  # rozegrany, ale wyniku jeszcze nie ma – poczekamy na wynik zamiast pokazywać jako przyszły
        con.execute(
            """INSERT INTO matches (id, competition, season, matchday, stage, utc_date, status,
                   home_id, away_id, home_goals, away_goals, ht_home, ht_away, updated_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)
               ON CONFLICT(id) DO UPDATE SET utc_date=excluded.utc_date, status=excluded.status,
                   matchday=COALESCE(excluded.matchday, matches.matchday),
                   home_goals=excluded.home_goals, away_goals=excluded.away_goals,
                   ht_home=COALESCE(excluded.ht_home, matches.ht_home),
                   ht_away=COALESCE(excluded.ht_away, matches.ht_away), updated_at=excluded.updated_at
               WHERE matches.status != 'FINISHED' OR excluded.status = 'FINISHED'""",
            (match_id(code, r["utc"][:10], home, away), code, season, r["matchday"], "REGULAR_SEASON",
             r["utc"], "FINISHED" if done else "TIMED", h_id, a_id,
             r["hg"] if done else None, r["ag"] if done else None, r["ht"][0], r["ht"][1], stamp))
        n += 1
        if r["venue"]:  # stadion gospodarza → lepsze geokodowanie i pogoda
            con.execute("""UPDATE teams SET venue=?, geo_status=CASE WHEN geo_status='failed' THEN NULL
                           ELSE geo_status END WHERE id=? AND venue IS NULL""", (r["venue"], h_id))
    con.commit()
    return n
