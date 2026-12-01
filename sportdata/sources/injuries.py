"""Kontuzje i zawieszenia – API-Football (api-sports.io). OPCJONALNE: działa tylko z APIFOOTBALL_KEY.
Uwaga: darmowy plan API-Football ma ograniczony dostęp do sezonów – sprawdź na
https://www.api-football.com/pricing, czy obejmuje bieżący sezon."""
from datetime import datetime, timezone
from ..config import APIFOOTBALL_KEY, LEAGUES
from ..http import get_json

BASE = "https://v3.football.api-sports.io"


def fetch_injuries(con, season):
    if not APIFOOTBALL_KEY:
        return None
    today = datetime.now(timezone.utc).date().isoformat()
    stamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
    con.execute("DELETE FROM injuries WHERE fixture_date < ?", (today,))
    n = 0
    for code, lg in LEAGUES.items():
        if not lg.get("apifootball"):
            continue
        res = get_json(f"{BASE}/injuries", {"league": lg["apifootball"], "season": season},
                       headers={"x-apisports-key": APIFOOTBALL_KEY},
                       rate_key="api-football", min_interval=6.5)
        if res.get("errors"):
            print(f"  API-Football {code}: {res['errors']}")
            continue
        for item in res.get("response", []):
            date = (item.get("fixture") or {}).get("date", "")[:10]
            if date < today:
                continue
            p = item.get("player") or {}
            con.execute("INSERT OR REPLACE INTO injuries VALUES (?,?,?,?,?,?,?)",
                        (item["team"]["name"], p.get("name"), p.get("type"), p.get("reason"),
                         date, code, stamp))
            n += 1
    con.commit()
    return n
