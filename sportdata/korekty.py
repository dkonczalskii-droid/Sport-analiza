"""Ręczne korekty wyników (data/korekty_wynikow.json) – gdy źródło zgubi wynik rozegranego meczu.
Wpis działa tylko dla meczu, który w bazie nie jest zakończony, więc nigdy nie nadpisuje wyniku ze źródła."""
import json
from datetime import datetime, timezone
from .config import ROOT

FILE = ROOT / "data" / "korekty_wynikow.json"


def apply(con, path=None):
    path = path or FILE
    if not path.exists():
        return "brak pliku korekt"
    try:
        entries = json.loads(path.read_text(encoding="utf-8")).get("mecze") or []
    except (ValueError, AttributeError) as e:
        raise ValueError(f"Plik {path.name} jest uszkodzony: {e}") from e
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    fixed, bad = [], []
    for e in entries:
        try:
            hg, ag = (int(x) for x in str(e["wynik"]).replace("-", ":").split(":"))
            mid = int(e["id"])
        except (KeyError, ValueError, TypeError):
            bad.append(str(e.get("mecz") or e))
            continue
        cur = con.execute("UPDATE matches SET status='FINISHED', home_goals=?, away_goals=?, updated_at=? "
                          "WHERE id=? AND status != 'FINISHED'", (hg, ag, now, mid))
        if cur.rowcount:
            fixed.append(e.get("mecz") or str(mid))
    con.commit()
    if bad:
        raise ValueError(f"Błędne wpisy w {path.name} (potrzebne id i wynik „2:1”): {', '.join(bad)}")
    return f"przywrócono {len(fixed)}: {', '.join(fixed)}" if fixed else "nic do poprawy"
