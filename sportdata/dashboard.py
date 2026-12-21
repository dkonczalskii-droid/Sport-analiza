"""Generuje docs/index.html – jeden plik z danymi w środku, publikowany przez GitHub Pages."""
import json
import re
import unicodedata
from datetime import timedelta
from .config import DOCS_DIR, LEAGUES, UPCOMING_DAYS, iso
from . import markets as markets_mod, season as season_mod, odds as odds_mod, coupon as coupon_mod, value as value_mod, clv as clv_mod, journal as journal_mod, stats, kalibracja as kal_mod, eliminacja as elim_mod
from .sources import propline, propline_rynki
from .model import (outcome, score_probs, pick, draw_flag, DRAW_GAP, DRAW_FLAG, market_probs, market_probs2, version, VALUE_EDGE, VALUE_EDGE_GROSS, TAX, VALUE_ODDS,
                    TRUST_GAP, FEW_MATCHES, MODEL_NOTES, _dt)


HIST = 8   # tyle ostatnich meczów drużyny trafia na stronę drużyny
SCORES_DAYS = 60   # tyle dni wstecz trafia do „scores” (rozliczanie własnego kuponu w przeglądarce)


def _norm(name):
    s = unicodedata.normalize("NFKD", name or "").encode("ascii", "ignore").decode().lower()
    s = re.sub(r"\b(fc|cf|afc|ac|as|sc|ssc|ud|cd|rc|sv|vfl|vfb|tsg|1\.|de|club|calcio|football)\b", " ", s)
    return re.sub(r"[^a-z0-9]+", " ", s).strip()


def _injuries_by_team(con, teams):
    rows = con.execute("SELECT * FROM injuries ORDER BY fixture_date").fetchall()
    out = {}
    for tid, t in teams.items():
        keys = {_norm(t["name"]), _norm(t["short_name"])} - {""}
        seen = set()
        for r in rows:
            n = _norm(r["team_name"])
            if n and any(n == k or n in k or k in n for k in keys) and r["player"] not in seen:
                seen.add(r["player"])
                out.setdefault(tid, []).append({"player": r["player"], "type": r["type"], "reason": r["reason"]})
    return out


def _standings(matches, teams):
    table = {}
    for m in matches:
        for tid, gf, ga in ((m["home_id"], m["home_goals"], m["away_goals"]),
                            (m["away_id"], m["away_goals"], m["home_goals"])):
            r = table.setdefault(tid, {"team": tid, "p": 0, "w": 0, "d": 0, "l": 0, "gf": 0, "ga": 0, "pts": 0, "form": []})
            r["p"] += 1; r["gf"] += gf; r["ga"] += ga
            res = "W" if gf > ga else ("D" if gf == ga else "L")
            r[res.lower()] += 1; r["pts"] += {"W": 3, "D": 1, "L": 0}[res]
            r["form"].append(res)
    rows = sorted(table.values(), key=lambda r: (-r["pts"], -(r["gf"] - r["ga"]), -r["gf"]))
    for r in rows:
        r["form"] = "".join(r["form"][-5:])
    return rows


def drift_warnings(d):
    """Teksty alarmów z model.drift (puste, gdy wszystko w normie)."""
    if not d:
        return []
    pc = lambda x: f"{x * 100:.0f}%"
    out = []
    if "gorszy" in d["alerts"]:
        out.append(f"Model w ostatnich {d['weeks']} tygodniach wyraźnie gorszy niż wcześniej (względem kursów log-loss "
                   f"+{d['delta']:.3f} na mecz) – prognozy traktuj ostrożnie")
    if "zbyt_pewny" in d["alerts"]:
        out.append(f"Prognozy z ostatnich {d['weeks']} tygodni są zbyt pewne: faworyt modelu wygrał w {pc(d['fav_hit'])} "
                   f"meczów, a model dawał mu średnio {pc(d['fav_p'])}")
    if "zbyt_ostrozny" in d["alerts"]:
        out.append(f"Prognozy z ostatnich {d['weeks']} tygodni są zbyt ostrożne: faworyt modelu wygrał w "
                   f"{pc(d['fav_hit'])} meczów, a model dawał mu średnio {pc(d['fav_p'])}")
    return out


def fresh_fair(pl, now, max_age_h=value_mod.FRESH_MAX_AGE_H):
    """Uczciwe szanse Pinnacle [1, X, 2] (bez marży, suma 1) z odczytu ≤ max_age_h godzin (wiek od fair_at); inaczej None.
    Do porównania „Kursy PL vs uczciwe” w aplikacji (tu, a nie w value.py, żeby nie zmieniać wersji modelu)."""
    if not pl or not pl.get("fair") or now is None:
        return None
    at = pl.get("fair_at") or pl.get("updated_at")
    if not at or not 0 <= (now - _dt(at)).total_seconds() / 3600 <= max_age_h:
        return None
    s = sum(pl["fair"])
    return [x / s for x in pl["fair"]]


def build(con, model, backtest, now, problems=None, coupon_bt=None, warnings=None, stat=None, kal=None):
    teams = {r["id"]: dict(r) for r in con.execute("SELECT * FROM teams")}
    wx = {r["match_id"]: dict(r) for r in con.execute("SELECT * FROM weather")}
    preds = {r["match_id"]: dict(r) for r in con.execute("SELECT * FROM predictions")}
    inj = _injuries_by_team(con, teams)
    book = odds_mod.by_match(con)
    vbets = {r["match_id"]: dict(r) for r in con.execute("SELECT * FROM value_bets")}
    pxs = propline_rynki.latest(con, now)   # gole O/U, BTTS, podwójna szansa, rożne, kartki (Mój kupon)
    pls = propline.latest(con)   # świeże kursy polskich bukmacherów – odniesienie dla value (value.reference)
    stat = stat or {}
    stat_pred = stat.get("pred") or {}   # rożne, kartki, faule, strzały: prognozy nadchodzących (markets.py)
    stat_saved = {r["match_id"]: dict(r) for r in con.execute("SELECT * FROM stat_predictions")}
    stat_done = markets_mod.by_match(con)
    team_out = {tid: {"name": t["short_name"] or t["name"], "crest": t["crest"]} for tid, t in teams.items()}

    def match_row(m):
        d = {"id": m["id"], "comp": m["competition"], "date": m["utc_date"], "status": m["status"],
             "home": m["home_id"], "away": m["away_id"], "hg": m["home_goals"], "ag": m["away_goals"],
             "md": m["matchday"]}
        if m["id"] in preds:
            p = preds[m["id"]]
            d["pred"] = {k: p[k] for k in ("p_home", "p_draw", "p_away", "exp_home", "exp_away",
                                           "p_over25", "p_btts", "top_score")}
            pr3 = [p["p_home"], p["p_draw"], p["p_away"]]
            d["pred"]["pick"] = pick(pr3)   # typ 1X2: X także przy wyrównanym meczu (model.DRAW_GAP)
            if draw_flag(pr3):
                d["pred"]["draw"] = 1       # 🤝 „mecz remisowy” (model.DRAW_FLAG)
            d["pred"]["elim"] = elim_mod.info(pr3)   # ✂️ eliminacja: skreślony wynik → podwójna szansa
            if p.get("m_home") is not None and p.get("blend_w", 1) < 1:
                d["pred"]["model"] = [p["m_home"], p["m_draw"], p["m_away"]]   # sam model, przed łączeniem
                d["pred"]["src"] = p.get("mkt_src")   # rynek w prognozie łączonej: pinnacle / pl / avg / sily
        o = book.get(m["id"])
        if o and (o["pre"] or o["closing"]):
            d["odds"] = [round(x, 2) for x in (o["pre"] or o["closing"])]
        v = vbets.get(m["id"])   # typ value zapisany przed meczem (value.track) – ten sam przed i po meczu
        if v:
            d["value"] = {"i": v["pick"], "ev": v["ev"], "odds": round(v["odds"], 2), "book": v.get("book"),
                          "max": round(v["odds_max"], 2) if v["odds_max"] and v["odds_max"] > v["odds"] + 0.005 else None}
        if "pred" in d and m["status"] in ("SCHEDULED", "TIMED"):   # „BRAK ZAKŁADU” z powodem albo typ value
            d["bet"] = value_mod.status([d["pred"]["p_home"], d["pred"]["p_draw"], d["pred"]["p_away"]],
                                        value_mod.reference(pls.get(m["id"]), now)[0], v,
                                        preds[m["id"]].get("mkt_src"))
        if o and o.get("ou_pre"):
            d["ou"] = {"odds": [round(x, 2) for x in o["ou_pre"]], "market": market_probs2(o["ou_pre"])[0]}
        if m["status"] in ("SCHEDULED", "TIMED"):   # własny kupon: najlepszy świeży kurs polskiego bukmachera (≤ 36 h)
            f = value_mod.fresh(pls.get(m["id"]), now)
            if f:
                d["pl"] = {"odds": [round(x, 2) for x in f["best"]],
                           "book": [value_mod.book_name(b) for b in (f.get("book") or [None] * 3)]}
                if f.get("sts"):   # kurs STS osobno (bukmacher właściciela)
                    d["pl"]["sts"] = [round(x, 2) for x in f["sts"]]
                if f.get("fortuna"):
                    d["pl"]["fortuna"] = [round(x, 2) for x in f["fortuna"]]
                fair = fresh_fair(f, now)   # uczciwe szanse Pinnacle (≤ 36 h) – „Kursy PL vs uczciwe”
                if fair:
                    d["pl"]["fair"] = [round(x, 4) for x in fair]
            if m["id"] in pxs:   # rynki dodatkowe: [linia, strona, kurs PL, bukmacher, STS, Pinnacle, uczciwa szansa]
                d["px"] = pxs[m["id"]]
        # kiedy nie ufać samemu modelowi (progi sprawdzone w backteście, zob. zakładka Model)
        warn = []
        if "pred" in d:
            p = preds[m["id"]]
            raw = [p["m_home"], p["m_draw"], p["m_away"]] if p.get("m_home") is not None else \
                  [p["p_home"], p["p_draw"], p["p_away"]]
            mk = market_probs((o or {}).get("pre"))
            if mk and max(abs(a - b) for a, b in zip(raw, mk)) >= TRUST_GAP:
                warn.append("rozbiezne")
            if min(model.n_matches.get(m["home_id"], 0), model.n_matches.get(m["away_id"], 0)) < FEW_MATCHES:
                warn.append("malo_danych")
        if warn:
            d["warn"] = warn
        if m["id"] in stat_pred and m["status"] in ("SCHEDULED", "TIMED"):
            d["sm"] = stat_pred[m["id"]]
        if m["id"] in stat_done:   # po meczu: faktyczne sumy i prognoza zapisana przed meczem (gdy była)
            sp = stat_saved.get(m["id"]) or {}
            d["sm_done"] = {k: [v, sp.get(k)] for k, v in stat_done[m["id"]].items()}
        if m["id"] in wx:
            w = wx[m["id"]]
            d["wx"] = {k: w[k] for k in ("temp_c", "precip_mm", "wind_kmh", "weather_code", "kind")}
        return d

    upcoming = [match_row(m) for m in con.execute(
        """SELECT * FROM matches WHERE status IN ('SCHEDULED','TIMED','IN_PLAY','PAUSED')
           AND utc_date < ? AND utc_date > ? ORDER BY utc_date""",
        (iso(now + timedelta(days=UPCOMING_DAYS)), iso(now - timedelta(hours=3))))]
    for u in upcoming:
        u["inj_home"] = inj.get(u["home"], [])
        u["inj_away"] = inj.get(u["away"], [])
    results = [match_row(m) for m in con.execute(
        """SELECT * FROM matches WHERE status='FINISHED' AND utc_date > ? ORDER BY utc_date DESC""",
        (iso(now - timedelta(days=10)),))]

    # własny kupon (rozliczany w przeglądarce): wyniki i mecze odwołane z ostatnich SCORES_DAYS dni,
    # żeby kupon zapisany w telefonie rozliczył się, nawet gdy aplikacja nie była otwierana przez kilka dni
    scores = {}
    for m in con.execute("""SELECT id, status, home_goals, away_goals FROM matches WHERE utc_date > ? AND utc_date < ?
                            AND (status IN ('POSTPONED','CANCELLED') OR (status='FINISHED' AND home_goals IS NOT NULL))""",
                         (iso(now - timedelta(days=SCORES_DAYS)), iso(now + timedelta(days=UPCOMING_DAYS)))):
        scores[m["id"]] = [m["home_goals"], m["away_goals"]] if m["status"] == "FINISHED" else m["status"][0]
    # sumy rożnych, kartek, fauli, strzałów tych meczów – rozliczanie takich typów we własnym kuponie
    stats_done = {i: stat_done[i] for i in scores if i in stat_done}

    # skuteczność prognoz zapisanych przed meczem (na żywo, nie backtest)
    live = {"n": 0, "log_loss": 0.0, "brier": 0.0, "hits": 0,
            "market_n": 0, "model_ll_m": 0.0, "market_ll": 0.0,
            "draws": 0, "x_n": 0, "x_hits": 0, "x_exp": 0.0, "x_fav_hits": 0, "x_fav_exp": 0.0,
            "flag_n": 0, "flag_draws": 0, "elim": elim_mod.new_live()}
    ll_pairs, versions = [], {}
    for m in con.execute("""SELECT m.home_goals hg, m.away_goals ag, p.* FROM predictions p
                            JOIN matches m ON m.id=p.match_id WHERE m.status='FINISHED' AND m.home_goals IS NOT NULL"""):
        probs, r = [m["p_home"], m["p_draw"], m["p_away"]], outcome(m["hg"], m["ag"])
        ll, br = score_probs(probs, r)
        hit = int(pick(probs) == r)
        live["draws"] += r == 1
        if pick(probs) == 1:
            # typ X porównany z tym, co dałby typ faworyta w tym samym meczu (uczciwa ocena reguły DRAW_GAP)
            fav = 0 if probs[0] >= probs[2] else 2
            live["x_n"] += 1; live["x_hits"] += r == 1; live["x_exp"] += probs[1]
            live["x_fav_hits"] += r == fav; live["x_fav_exp"] += probs[fav]
        if draw_flag(probs):
            live["flag_n"] += 1; live["flag_draws"] += r == 1
        elim_mod.add_live(live["elim"], probs, r, hit)
        live["n"] += 1; live["log_loss"] += ll; live["brier"] += br
        live["hits"] += hit
        v = versions.setdefault(m["model_version"] or "", {"n": 0, "ll": 0.0, "hits": 0})
        v["n"] += 1; v["ll"] += ll; v["hits"] += hit
        o = book.get(m["match_id"]) or {}
        mp = market_probs(o.get("pre"))
        if mp:   # porównanie z rynkiem na kursach sprzed meczu (te same, które widać w aplikacji)
            live["market_n"] += 1; live["model_ll_m"] += ll; live["market_ll"] += score_probs(mp, r)[0]
            ll_pairs.append((ll, score_probs(mp, r)[0]))
    if live["n"]:
        for k in ("log_loss", "brier"):
            live[k] /= live["n"]
        live["accuracy"] = live["hits"] / live["n"]
        ci = stats.wilson(live["hits"], live["n"])
        live["accuracy_ci"] = [ci["lo"], ci["hi"]]
    if live["market_n"]:
        live["model_ll_m"] /= live["market_n"]; live["market_ll"] /= live["market_n"]
        d = stats.paired_diff([a for a, _ in ll_pairs], [b for _, b in ll_pairs])
        live["diff_ci"] = [d["lo"], d["hi"]] if d["lo"] is not None else None

    # wersje modelu: od kiedy liczyły prognozy i jak wypadły prognozy już rozegranych meczów
    model_versions = []
    for r in con.execute("SELECT * FROM model_versions ORDER BY first_seen DESC"):
        v = versions.pop(r["version"], None)
        model_versions.append({"version": r["version"], "first": r["first_seen"], "last": r["last_seen"],
                               "notes": r["notes"], "n": v["n"] if v else 0,
                               "log_loss": v["ll"] / v["n"] if v else None, "accuracy": v["hits"] / v["n"] if v else None})
    for k, v in versions.items():   # prognozy sprzed wersjonowania (model_version = NULL)
        model_versions.append({"version": k or None, "first": None, "last": None, "notes": None, "n": v["n"],
                               "log_loss": v["ll"] / v["n"], "accuracy": v["hits"] / v["n"]})

    # ostatnie mecze każdej drużyny (strona drużyny): [data, rozgrywki, gospodarz, gość, gole g., gole g.]
    hist = {}
    for m in con.execute("""SELECT utc_date, competition, home_id, away_id, home_goals, away_goals FROM matches
                            WHERE status='FINISHED' AND home_goals IS NOT NULL AND utc_date > ?
                            ORDER BY utc_date DESC""", (iso(now - timedelta(days=400)),)):
        for t in (m["home_id"], m["away_id"]):
            h = hist.setdefault(t, [])
            if len(h) < HIST:
                h.append([m["utc_date"][:16], m["competition"], m["home_id"], m["away_id"],
                          m["home_goals"], m["away_goals"]])

    leagues = {}
    for code, lg in LEAGUES.items():
        season = con.execute("SELECT MAX(season) s FROM matches WHERE competition=?", (code,)).fetchone()["s"]
        if season is None:
            continue
        ms = [dict(r) for r in con.execute(
            """SELECT * FROM matches WHERE competition=? AND season=? AND status='FINISHED'
               AND home_goals IS NOT NULL""", (code, season))]
        ratings = model.ratings(code)
        mu, home_adv = model.params(code)
        ids = {i for r in con.execute("SELECT home_id, away_id FROM matches WHERE competition=? AND season=?",
                                      (code, season)) for i in r}
        note = None
        if lg["source"] == "football-data.co.uk" and not lg.get("terminarz"):
            note = (f"{lg['name']}: terminarz obejmuje tylko najbliższą kolejkę. Pojawia się we wtorki (mecze w tygodniu) "
                    "i w piątki (weekend), a wyniki 1–3 dni po meczu.")
        cup = code == "CL" or lg.get("puchar")
        leagues[code] = {
            "name": lg["name"], "season": season, "mu": mu, "home_adv": home_adv, "note": note,
            "table": [] if cup else _standings(ms, teams),
            "sim": None if cup else season_mod.simulate(model, code, ms, [dict(r) for r in con.execute(
                """SELECT * FROM matches WHERE competition=? AND season=? AND status IN ('SCHEDULED','TIMED','POSTPONED')""",
                (code, season))]),
            "ratings": sorted(({"team": t, **ratings[t]} for t in ids if t in ratings),
                              key=lambda r: r["xg_against"] - r["xg_for"]),
        }

    # alarm „model się psuje” (model.drift): żółty pasek w aplikacji obok innych ostrzeżeń
    # i alarm z codziennej kontroli kalibracji (kalibracja.py): nowa wersja modelu gorsza od poprzedniej
    if kal is None:
        try:
            kal = kal_mod.check(con, now)
        except Exception as e:   # kontrola nie może zablokować strony
            print(f"  ✗ kontrola kalibracji: {e}")
    kal = dict(kal) if kal else None
    warnings = list(warnings or []) + drift_warnings((backtest or {}).get("drift")) + kal_mod.warnings(kal)
    payload = {"generated": now.isoformat(timespec="minutes"), "teams": team_out, "leagues": leagues,
               "problems": problems or [], "warnings": warnings or [],
               "value": value_mod.summary(con), "journal": {**journal_mod.summary(con), "backtest": journal_mod.backtest(con)}, "clv": clv_mod.live(con), "versions": model_versions, "kalibracja": kal, "coupon": {**coupon_mod.summary(con), "backtest": coupon_bt}, "upcoming": upcoming, "results": results, "scores": scores, "stats": stats_done, "hist": hist, "backtest": backtest, "live": live,
               "markets": {"meta": {k: {"name": v["name"], "icon": v["icon"], "r": v["r"]} for k, v in markets_mod.MARKETS.items()},
                           "backtest": stat.get("backtest")},
               "model": {"version": version(), "mu": model.mu, "home_adv": model.home_adv, "value_edge": VALUE_EDGE, "value_edge_gross": VALUE_EDGE_GROSS, "tax": TAX, "value_odds": VALUE_ODDS,
                         "draw_gap": DRAW_GAP, "draw_flag": DRAW_FLAG, "elim": elim_mod.meta(TAX),
                         "blend_w": (backtest or {}).get("blend", {}) and backtest["blend"]["w"]}}
    # drużyny z kalendarzem .ics (kalendarz.build w tym samym przebiegu) → przycisk 📅 na stronie drużyny
    payload["cal"] = sorted(int(f.stem) for f in (DOCS_DIR / "kalendarz").glob("*.ics") if f.stem.isdigit())
    DOCS_DIR.mkdir(exist_ok=True)
    template = (DOCS_DIR.parent / "sportdata" / "dashboard_template.html").read_text(encoding="utf-8")
    data = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
    (DOCS_DIR / "index.html").write_text(template.replace("/*__DATA__*/null", data), encoding="utf-8")
    return f"{len(upcoming)} nadchodzących, {len(results)} wyników → docs/index.html"
