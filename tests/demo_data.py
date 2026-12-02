"""Wypełnia bazę danymi syntetycznymi (drużyny o znanej sile) – do testów i podglądu dashboardu bez API."""
import math
import random
from datetime import datetime, timedelta, timezone


def poisson(rng, lam):
    L, k, p = math.exp(-lam), 0, 1.0
    while True:
        p *= rng.random()
        if p <= L:
            return k
        k += 1


def fill(con, seed=1):
    rng = random.Random(seed)
    now = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
    truth, mid = {}, 1
    for li, code in enumerate(["PL", "BL1"]):
        ids = list(range(100 * (li + 1), 100 * (li + 1) + 12))
        for t in ids:
            truth[t] = (math.exp(rng.gauss(0, 0.3)), math.exp(rng.gauss(0, 0.25)))
            con.execute("INSERT OR REPLACE INTO teams (id,name,short_name,crest,lat,lon,geo_status) VALUES (?,?,?,?,?,?,?)",
                        (t, f"{code} Team {t % 100} FC", f"{code} Team {t % 100}", None, 51.5, -0.1, "ok"))
        start = now - timedelta(days=475)
        for rnd in range(70):  # ~2 sezony po 35 kolejek co 7 dni
            day = start + timedelta(days=7 * rnd)
            rng.shuffle(ids)
            for h, a in zip(ids[::2], ids[1::2]):
                date = day + timedelta(hours=rng.choice([13, 15, 17, 19]))
                done = date < now
                hg = poisson(rng, 1.35 * 1.25 * truth[h][0] * truth[a][1]) if done else None
                ag = poisson(rng, 1.35 * truth[a][0] * truth[h][1]) if done else None
                con.execute("INSERT INTO matches VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                            (mid, code, now.year - 1 if rnd < 35 else now.year, rnd % 35 + 1, "REGULAR_SEASON",
                             date.isoformat().replace("+00:00", "Z"), "FINISHED" if done else "TIMED",
                             h, a, hg, ag, None, None, now.isoformat()))
                if done:   # rożne, kartki, faule, strzały: zależne od siły drużyn (markets.py)
                    ah, aa, dh, da = truth[h][0], truth[a][0], truth[h][1], truth[a][1]
                    con.execute("INSERT OR REPLACE INTO match_stats VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                                (code, h, a, date.date().isoformat(),
                                 poisson(rng, 5.4 * ah ** 2 * da), poisson(rng, 4.4 * aa ** 2 * dh),
                                 poisson(rng, 1.9 * dh), poisson(rng, 2.2 * da), 0, 0,
                                 poisson(rng, 11.5 * dh ** 2), poisson(rng, 12.3 * da ** 2),
                                 poisson(rng, 13.5 * ah ** 2), poisson(rng, 11 * aa ** 2), None))
                con.execute("INSERT INTO weather VALUES (?,?,?,?,?,?,?)",
                            (mid, rng.uniform(-2, 18), rng.choice([0, 0, 0.4, 2.1]), rng.uniform(5, 35),
                             rng.choice([0, 2, 3, 61, 71]), "observed" if done else "forecast", now.isoformat()))
                mid += 1
    con.execute("INSERT INTO injuries VALUES (?,?,?,?,?,?,?)",
                ("PL Team 1", "Jan Kowalski", "Missing Fixture", "Knee Injury",
                 (now + timedelta(days=3)).date().isoformat(), "PL", now.isoformat()))
    con.commit()
    return truth
