"""Kalendarze meczów (.ics) do subskrypcji w Kalendarzu iPhone'a i iPada.

- docs/kalendarz/<id drużyny>.ics: mecze jednej drużyny (ostatnie 60 dni i wszystkie znane nadchodzące),
- docs/kalendarz/ulubione.ics: mecze drużyn z data/ulubione.json w jednym kalendarzu.
Opis wydarzenia: rozgrywki, prognoza 1/X/2, oczekiwane gole, najbardziej prawdopodobny wynik, a po meczu wynik.
Kalendarz odświeża się sam (iPhone pobiera plik co kilka godzin), a pliki powstają przy każdej aktualizacji."""
import shutil
from datetime import datetime, timedelta
from .config import DOCS_DIR, LEAGUES, iso
from . import ulubione

OUT = DOCS_DIR / "kalendarz"
DAYS_BACK = 60          # ile dni wstecz trzymać rozegrane mecze w kalendarzu
DURATION = "PT2H"       # mecz + przerwa
APP_URL = "https://dkonczalskii-droid.github.io/Sport-analiza/"


def _esc(s):
    return str(s).replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")


def _fold(line):
    """Linie dłuższe niż 75 bajtów zawijane wg RFC 5545 (bez rozcinania znaków UTF-8)."""
    out, cur, size = [], "", 0
    for ch in line:
        n = len(ch.encode("utf-8"))
        if size + n > (75 if not out else 74):
            out.append(cur)
            cur, size = "", 0
        cur += ch
        size += n
    out.append(cur)
    return "\r\n ".join(out)


def _stamp(utc):
    return utc.replace("-", "").replace(":", "")[:15] + "Z"   # 2026-12-02T19:00:00Z → 20261202T190000Z


def _pct(x):
    return f"{round(x * 100)}%"


def event(m, names, now_stamp):
    """Jedno wydarzenie VEVENT dla meczu (wiersz z matches + prognoza z predictions)."""
    home, away = names.get(m["home_id"], "?"), names.get(m["away_id"], "?")
    comp = LEAGUES.get(m["competition"], {}).get("name", m["competition"])
    done = m["status"] == "FINISHED" and m["home_goals"] is not None
    title = f"{home} {m['home_goals']}:{m['away_goals']} {away}" if done else f"{home} – {away}"
    desc = [comp]
    if m["p_home"] is not None:
        desc.append(f"Prognoza: 1 {_pct(m['p_home'])} · X {_pct(m['p_draw'])} · 2 {_pct(m['p_away'])}")
        desc.append(f"Oczekiwane gole: {m['exp_home']:.1f}:{m['exp_away']:.1f}".replace(".", ","))
        if m["top_score"]:
            desc.append(f"Najbardziej prawdopodobny wynik: {m['top_score']}")
        if done:
            r = 0 if m["home_goals"] > m["away_goals"] else 1 if m["home_goals"] == m["away_goals"] else 2
            fav = max(range(3), key=lambda i: (m["p_home"], m["p_draw"], m["p_away"])[i])
            desc.append("Typ modelu trafiony ✓" if fav == r else "Typ modelu nietrafiony ✗")
    if m["status"] in ("POSTPONED", "CANCELLED", "SUSPENDED"):
        desc.append("Mecz przełożony lub odwołany")
    desc.append(APP_URL)
    lines = ["BEGIN:VEVENT", f"UID:mecz-{m['id']}@sport-analiza", f"DTSTAMP:{now_stamp}",
             f"DTSTART:{_stamp(m['utc_date'])}", f"DURATION:{DURATION}",
             f"SUMMARY:{_esc(('⚽ ' if not done else '') + title)}", f"DESCRIPTION:{_esc(chr(10).join(desc))}",
             f"URL:{APP_URL}"]
    if m["status"] in ("POSTPONED", "CANCELLED"):
        lines.append("STATUS:CANCELLED")
    lines.append("END:VEVENT")
    return lines


def ics(name, events, now_stamp):
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Sport Analiza//PL", "CALSCALE:GREGORIAN",
             "METHOD:PUBLISH", f"X-WR-CALNAME:{_esc(name)}", "X-WR-TIMEZONE:Europe/Warsaw",
             "REFRESH-INTERVAL;VALUE=DURATION:PT6H", "X-PUBLISHED-TTL:PT6H"]
    for e in events:
        lines += e
    lines.append("END:VCALENDAR")
    return "\r\n".join(_fold(l) for l in lines) + "\r\n"


def build(con, now, out=OUT):
    """Zapisuje kalendarze wszystkich drużyn z meczami w oknie i kalendarz ulubionych. Zwraca opis do logu."""
    names = {r["id"]: r["short_name"] or r["name"] for r in con.execute("SELECT id, name, short_name FROM teams")}
    rows = con.execute("""SELECT m.*, p.p_home, p.p_draw, p.p_away, p.exp_home, p.exp_away, p.top_score
                          FROM matches m LEFT JOIN predictions p ON p.match_id=m.id
                          WHERE m.utc_date > ? ORDER BY m.utc_date""",
                       (iso(now - timedelta(days=DAYS_BACK)),)).fetchall()
    now_stamp = _stamp(iso(now))
    by_team = {}
    for m in rows:
        ev = event(m, names, now_stamp)
        for t in (m["home_id"], m["away_id"]):
            by_team.setdefault(t, []).append(ev)
    if out.exists():
        shutil.rmtree(out)   # drużyny, które wypadły z lig, nie zostawiają starych plików
    out.mkdir(parents=True)
    for t, evs in by_team.items():
        (out / f"{t}.ics").write_text(ics(f"⚽ {names.get(t, 'Drużyna')}", evs, now_stamp), encoding="utf-8")
    fav = ulubione.team_ids(con)
    fav_events, seen = [], set()
    for m in rows:
        if (m["home_id"] in fav or m["away_id"] in fav) and m["id"] not in seen:
            seen.add(m["id"])
            fav_events.append(event(m, names, now_stamp))
    (out / "ulubione.ics").write_text(ics("⚽ Ulubione drużyny", fav_events, now_stamp), encoding="utf-8")
    return f"{len(by_team)} kalendarzy drużyn, ulubione: {len(fav)} drużyn, {len(fav_events)} meczów"
