"""Powiadomienia na telefon przez ntfy.sh (darmowe, bez konta): aplikacja ntfy na iPhonie subskrybuje temat,
a przebieg w GitHub Actions wysyła na niego wiadomości.

- rano (pierwszy przebieg dnia przed 12:00 czasu polskiego): mecze ulubionych drużyn dziś z prognozą, kupon dnia,
  liczba dzisiejszych meczów i najpewniejsze typy,
- wieczorem (przebieg po 18:00): wyniki dzisiejszych meczów ulubionych i rozliczenie kuponu – tylko gdy jest o czym pisać,
- przy problemach z danymi (kontrola lig): alarm z wysokim priorytetem, ten sam zestaw problemów najwyżej raz dziennie,
- gdy nowa wersja modelu wypada gorzej od poprzedniej (kontrola kalibracji, kalibracja.py): alarm raz dziennie,
  dopóki alarm trwa.

Sekret NTFY_TOPIC = nazwa tematu (działa jak hasło: kto ją zna, czyta wiadomości), bez niego krok jest pomijany.
Każde powiadomienie wysyłamy najwyżej raz (tabela `notifications`); gdy wysyłka się nie uda, następny przebieg
spróbuje ponownie."""
import hashlib
import os
from datetime import datetime, timedelta, timezone
from .config import LEAGUES, iso
from .coupon import PL_TZ, label as leg_label
from . import ulubione, kalibracja
from .model import pick

SERVER = os.environ.get("NTFY_SERVER", "https://ntfy.sh").rstrip("/")
APP_URL = "https://dkonczalskii-droid.github.io/Sport-analiza/"
MORNING_BEFORE = 12     # poranne podsumowanie: przebiegi przed tą godziną (czas polski)
EVENING_FROM = 18       # wieczorne wyniki: przebiegi od tej godziny
TOP = 3                 # ile „najpewniejszych” meczów w porannym podsumowaniu
DAYS = ["pon", "wt", "śr", "czw", "pt", "sob", "niedz"]
MONTHS = ["sty", "lut", "mar", "kwi", "maj", "cze", "lip", "sie", "wrz", "paź", "lis", "gru"]

SCHEMA = """
CREATE TABLE IF NOT EXISTS notifications (
    day TEXT, kind TEXT,             -- dzień (czas polski) i rodzaj: rano / wieczor / problemy-<skrót>
    sent_at TEXT, title TEXT, body TEXT,
    PRIMARY KEY (day, kind)
);
"""


def _local(utc):
    return datetime.fromisoformat(utc.replace("Z", "+00:00")).astimezone(PL_TZ)


def _pct(x):
    return f"{round(x * 100)}%"


def _day_bounds(now):
    """Początek i koniec dzisiejszego dnia (czas polski) jako tekst UTC do porównań w SQLite."""
    loc = now.astimezone(PL_TZ)
    start = loc.replace(hour=0, minute=0, second=0, microsecond=0)
    return iso(start.astimezone(timezone.utc)), iso((start + timedelta(days=1)).astimezone(timezone.utc))


def _today(con, now):
    a, b = _day_bounds(now)
    return con.execute("""SELECT m.*, p.p_home, p.p_draw, p.p_away, th.name hn, th.short_name hs, ta.name an, ta.short_name as_
                          FROM matches m LEFT JOIN predictions p ON p.match_id=m.id
                          LEFT JOIN teams th ON th.id=m.home_id LEFT JOIN teams ta ON ta.id=m.away_id
                          WHERE m.utc_date >= ? AND m.utc_date < ? ORDER BY m.utc_date""", (a, b)).fetchall()


def _names(m):
    return f"{m['hs'] or m['hn'] or '?'} – {m['as_'] or m['an'] or '?'}"


def _probs(m):
    return f"1 {_pct(m['p_home'])} · X {_pct(m['p_draw'])} · 2 {_pct(m['p_away'])}" if m["p_home"] is not None else "bez prognozy"


def _comp(m):
    return LEAGUES.get(m["competition"], {}).get("name", m["competition"])


def _coupon(con, day):
    c = con.execute("SELECT * FROM coupons WHERE day=?", (day,)).fetchone() if _has(con, "coupons") else None
    if not c or c["status"] == "none":
        return c, []
    legs = con.execute("""SELECT l.*, th.short_name hs, th.name hn, ta.short_name as_, ta.name an, m.utc_date
                          FROM coupon_legs l LEFT JOIN matches m ON m.id=l.match_id
                          LEFT JOIN teams th ON th.id=m.home_id LEFT JOIN teams ta ON ta.id=m.away_id
                          WHERE l.day=? ORDER BY m.utc_date""", (day,)).fetchall()
    return c, legs


def _has(con, table):
    return con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone() is not None


def morning(con, now, fav):
    """(tytuł, treść) porannego podsumowania."""
    loc = now.astimezone(PL_TZ)
    title = f"Sport Analiza · {DAYS[loc.weekday()]} {loc.day} {MONTHS[loc.month - 1]}"
    ms = [m for m in _today(con, now) if m["status"] not in ("POSTPONED", "CANCELLED", "FINISHED")]
    parts = []
    mine = [m for m in ms if m["home_id"] in fav or m["away_id"] in fav]
    if mine:
        parts.append("⭐ Ulubione dziś:\n" + "\n".join(
            f"{_local(m['utc_date']):%H:%M} {_names(m)} ({_comp(m)})\n   {_probs(m)}" for m in mine))
    c, legs = _coupon(con, loc.date().isoformat())
    if legs:
        parts.append(f"🎟️ Kupon dnia: kurs {c['odds']:.2f}, szansa {_pct(c['prob'])}\n".replace(".", ",") + "\n".join(
            f"• {_local(l['utc_date']):%H:%M} {_names(l)}: {leg_label(l['market'], l['pick'], l['line'] if 'line' in l.keys() else None)} @{l['odds']:.2f}".replace(".", ",")
            + (f" ({l['book']})" if "book" in l.keys() and l["book"] else "") for l in legs))
    elif c is not None:
        parts.append("🎟️ Dziś bez kuponu (za mało pewnych typów z kursami).")
    if ms:
        sure = sorted((m for m in ms if m["p_home"] is not None),
                      key=lambda m: -max(m["p_home"], m["p_draw"], m["p_away"]))[:TOP]
        line = f"📅 Dziś {len(ms)} {'mecz' if len(ms) == 1 else 'mecze' if 2 <= len(ms) % 10 <= 4 and not 12 <= len(ms) % 100 <= 14 else 'meczów'}."
        if sure:
            pick = lambda m: max(range(3), key=lambda i: (m["p_home"], m["p_draw"], m["p_away"])[i])
            line += " Najpewniejsze:\n" + "\n".join(
                f"• {_names(m)}: {'1X2'[pick(m)]} ({_pct((m['p_home'], m['p_draw'], m['p_away'])[pick(m)])})" for m in sure)
        parts.append(line)
    else:
        parts.append("📅 Dziś brak meczów w obserwowanych ligach.")
    return title, "\n\n".join(parts)


def evening(con, now, fav):
    """(tytuł, treść) wieczornych wyników albo None, gdy nie ma o czym pisać."""
    parts = []
    done = [m for m in _today(con, now) if (m["home_id"] in fav or m["away_id"] in fav)
            and m["status"] == "FINISHED" and m["home_goals"] is not None]
    if done:
        lines = []
        for m in done:
            hg, ag = m["home_goals"], m["away_goals"]
            line = f"{m['hs'] or m['hn']} {hg}:{ag} {m['as_'] or m['an']}"
            if m["p_home"] is not None:
                r = 0 if hg > ag else 1 if hg == ag else 2
                fav_pick = pick((m["p_home"], m["p_draw"], m["p_away"]))
                line += " ✓ typ trafiony" if fav_pick == r else " ✗ typ nietrafiony"
            lines.append(line)
        parts.append("⭐ Wyniki ulubionych:\n" + "\n".join(lines))
    c, _ = _coupon(con, now.astimezone(PL_TZ).date().isoformat())
    if c is not None and c["status"] in ("won", "lost", "void"):
        parts.append({"won": "🎟️ Kupon dnia wygrany 🎉", "lost": "🎟️ Kupon dnia przegrany",
                      "void": "🎟️ Kupon dnia zwrócony (mecz przełożony)"}[c["status"]])
    return ("Sport Analiza · wyniki", "\n\n".join(parts)) if parts else None


def post(topic, title, body, priority=3, tags=("soccer",)):
    """Wysyła wiadomość przez API JSON ntfy (polskie znaki w tytule działają tylko tak)."""
    from .http import session
    r = session.post(SERVER, json={"topic": topic, "title": title, "message": body, "priority": priority,
                                   "tags": list(tags), "click": APP_URL}, timeout=30)
    r.raise_for_status()


def send(con, now, problems=None, topic=None, sender=post, kal=None):
    """Wysyła należne dziś powiadomienia (każde najwyżej raz). Zwraca opis do logu."""
    topic = topic if topic is not None else os.environ.get("NTFY_TOPIC", "").strip()
    if not topic:
        return "pominięte (brak sekretu NTFY_TOPIC)"
    con.executescript(SCHEMA)
    day, hour = now.astimezone(PL_TZ).date().isoformat(), now.astimezone(PL_TZ).hour
    sent = {r["kind"] for r in con.execute("SELECT kind FROM notifications WHERE day=?", (day,))}
    fav = ulubione.team_ids(con)
    todo = []
    if problems:
        key = "problemy-" + hashlib.sha1("\n".join(sorted(problems)).encode()).hexdigest()[:8]
        if key not in sent:
            body = "\n".join(f"• {p}" for p in problems[:10]) + (f"\n… i {len(problems) - 10} więcej" if len(problems) > 10 else "")
            todo.append((key, "⚠️ Sport Analiza: problem z danymi", body, 4, ("warning",)))
    kal_warn = kalibracja.warnings(kal)
    if kal_warn:
        key = "kalibracja-" + kal["current"]["new"].split("+")[0]
        if key not in sent:
            todo.append((key, "📉 Sport Analiza: nowa wersja modelu gorsza", "\n".join(f"• {w}" for w in kal_warn), 4,
                         ("chart_with_downwards_trend",)))
    if hour < MORNING_BEFORE and "rano" not in sent:
        todo.append(("rano", *morning(con, now, fav), 3, ("soccer",)))
    if hour >= EVENING_FROM and "wieczor" not in sent:
        ev = evening(con, now, fav)
        if ev:
            todo.append(("wieczor", *ev, 3, ("soccer",)))
    for kind, title, body, prio, tags in todo:
        sender(topic, title, body, prio, tags)
        con.execute("INSERT OR REPLACE INTO notifications VALUES (?,?,?,?,?)",
                    (day, kind, now.isoformat(timespec="seconds"), title, body))
        con.commit()
    return f"wysłano {len(todo)}: {', '.join(k for k, *_ in todo)}" if todo else "nic nowego do wysłania"
