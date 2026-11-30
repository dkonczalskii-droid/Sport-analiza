"""Pogoda na stadionie w godzinie meczu – Open-Meteo (darmowe, bez klucza).
Lokalizacje stadionów: OpenStreetMap Nominatim (raz na klub, wynik zapisany w bazie)
+ ręczne poprawki w data/venues.json: {"Nazwa klubu": [lat, lon]}."""
import json
import re
from datetime import datetime, timedelta, timezone
from ..config import iso, VENUES_OVERRIDE, WEATHER_DAYS_BACK, WEATHER_DAYS_AHEAD
from ..http import get_json

NOMINATIM = "https://nominatim.openstreetmap.org/search"
OM_GEOCODE = "https://geocoding-api.open-meteo.com/v1/search"
OM_FORECAST = "https://api.open-meteo.com/v1/forecast"


def _nominatim(query, country):
    params = {"q": query, "format": "json", "limit": 1}
    if country:
        params["countrycodes"] = country
    res = get_json(NOMINATIM, params, rate_key="nominatim", min_interval=1.1)
    return (float(res[0]["lat"]), float(res[0]["lon"])) if res else None


def _city_candidates(address):
    # "Sir Matt Busby Way Manchester M16 0RA" -> próbujemy słów bez cyfr, od końca
    words = [w for w in re.split(r"[\s,]+", address or "") if w and not re.search(r"\d", w)]
    return list(reversed(words))[:4]


def _om_city(name, country):
    res = get_json(OM_GEOCODE, {"name": name, "count": 5}, rate_key="open-meteo", min_interval=0.2)
    for r in (res or {}).get("results", []):
        if not country or r.get("country_code", "").lower() == country:
            return r["latitude"], r["longitude"]
    return None


def geocode_teams(con, limit=250):
    overrides = {}
    if VENUES_OVERRIDE.exists():
        overrides = json.loads(VENUES_OVERRIDE.read_text(encoding="utf-8"))
    for name, (lat, lon) in overrides.items():
        con.execute("UPDATE teams SET lat=?, lon=?, geo_status='manual' WHERE name=? OR short_name=?",
                    (lat, lon, name, name))
    rows = con.execute("""SELECT * FROM teams WHERE geo_status IS NULL
                          AND (venue IS NOT NULL OR address IS NOT NULL) LIMIT ?""", (limit,)).fetchall()
    done = 0
    for t in rows:
        pos = None
        try:
            if t["venue"]:
                pos = _nominatim(t["venue"], t["country"])
            if not pos and t["address"]:
                pos = _nominatim(t["address"], t["country"])
            for city in [] if pos else _city_candidates(t["address"]):
                pos = _om_city(city, t["country"])
                if pos:
                    break
        except Exception as e:  # sieć/limit – spróbujemy jutro
            print(f"  geokodowanie {t['name']}: {e}")
            continue
        con.execute("UPDATE teams SET lat=?, lon=?, geo_status=? WHERE id=?",
                    (pos[0] if pos else None, pos[1] if pos else None, "ok" if pos else "failed", t["id"]))
        done += 1
    con.commit()
    return done


def fetch_weather(con):
    now = datetime.now(timezone.utc)
    start = iso(now - timedelta(days=WEATHER_DAYS_BACK))
    end = iso(now + timedelta(days=WEATHER_DAYS_AHEAD))
    rows = con.execute(
        """SELECT m.id, m.utc_date, t.lat, t.lon FROM matches m JOIN teams t ON t.id = m.home_id
           WHERE m.utc_date BETWEEN ? AND ? AND t.lat IS NOT NULL""", (start, end)).fetchall()
    by_loc = {}
    for r in rows:
        by_loc.setdefault((round(r["lat"], 3), round(r["lon"], 3)), []).append(r)
    locs = list(by_loc)
    stamp = now.isoformat(timespec="seconds")
    saved = 0
    for i in range(0, len(locs), 50):  # Open-Meteo przyjmuje wiele lokalizacji w jednym zapytaniu
        chunk = locs[i:i + 50]
        res = get_json(OM_FORECAST, {
            "latitude": ",".join(str(l[0]) for l in chunk),
            "longitude": ",".join(str(l[1]) for l in chunk),
            "hourly": "temperature_2m,precipitation,wind_speed_10m,weather_code",
            "past_days": WEATHER_DAYS_BACK, "forecast_days": min(16, WEATHER_DAYS_AHEAD + 1),
            "timezone": "UTC",
        }, rate_key="open-meteo", min_interval=0.5)
        if isinstance(res, dict):
            res = [res]
        for loc, data in zip(chunk, res):
            h = data["hourly"]
            index = {t: k for k, t in enumerate(h["time"])}
            for m in by_loc[loc]:
                kick = datetime.fromisoformat(m["utc_date"].replace("Z", "+00:00"))
                # środek meczu ≈ kickoff + 1h
                k = index.get((kick + timedelta(hours=1)).strftime("%Y-%m-%dT%H:00"))
                if k is None:
                    continue
                con.execute(
                    """INSERT OR REPLACE INTO weather VALUES (?,?,?,?,?,?,?)""",
                    (m["id"], h["temperature_2m"][k], h["precipitation"][k], h["wind_speed_10m"][k],
                     h["weather_code"][k], "observed" if kick < now else "forecast", stamp))
                saved += 1
    con.commit()
    return saved
