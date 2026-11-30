import os
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ["SPORTDATA_DB"] = str(Path(tempfile.mkdtemp()) / "test.db")

from sportdata import db, model as mdl, run  # noqa: E402
from tests.demo_data import fill  # noqa: E402


def spearman(a, b):
    ra = {k: i for i, k in enumerate(sorted(a, key=a.get))}
    rb = {k: i for i, k in enumerate(sorted(b, key=b.get))}
    n = len(a)
    return 1 - 6 * sum((ra[k] - rb[k]) ** 2 for k in a) / (n * (n * n - 1))


def test_all():
    con = db.connect(Path(os.environ["SPORTDATA_DB"]))
    truth = fill(con)
    now = datetime.now(timezone.utc)
    played = run.finished_matches(con)
    m = mdl.PoissonModel().fit(played, now)
    rho_att = spearman({t: truth[t][0] for t in truth}, m.att)
    rho_def = spearman({t: truth[t][1] for t in truth}, m.dfn)
    print(f"korelacja rang: atak {rho_att:.2f}, obrona {rho_def:.2f}; μ={m.mu:.2f} H={m.home_adv:.2f}")
    assert rho_att > 0.7 and rho_def > 0.5
    assert 1.1 < m.home_adv < 1.45

    p = m.predict(100, 101)
    assert abs(p["p_home"] + p["p_draw"] + p["p_away"] - 1) < 1e-9

    bt = mdl.backtest(played, now, weeks=8)
    print("backtest:", bt)
    assert bt["model"]["log_loss"] < bt["baseline"]["log_loss"]

    assert run.predict_upcoming(con, m, now) > 0
    from sportdata import dashboard
    out = dashboard.build(con, m, bt, now)
    html = (ROOT / "docs" / "index.html").read_text(encoding="utf-8")
    assert "/*__DATA__*/null" not in html and "Jan Kowalski" in html
    # aplikacja na telefon (PWA): pliki muszą leżeć w docs/, bo workflow publikuje cały katalog
    assert 'rel="manifest"' in html and 'rel="apple-touch-icon"' in html and "sw.js" in html
    import json
    man = json.loads((ROOT / "docs" / "manifest.webmanifest").read_text(encoding="utf-8"))
    for f in ["sw.js", "icons/apple-touch-icon.png"] + [i["src"] for i in man["icons"]]:
        assert (ROOT / "docs" / f).is_file(), f
    print(out)


if __name__ == "__main__":
    test_all()
    print("OK")
