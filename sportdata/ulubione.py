"""Ulubione drużyny po stronie serwera (data/ulubione.json) – dla powiadomień i kalendarza ulubione.ics.
Gwiazdki w aplikacji żyją tylko w pamięci telefonu, więc przebieg w GitHub Actions ich nie widzi.
Plik edytowany ręcznie na github.com, dlatego błędy opisujemy po polsku, a dopasowanie jest wyrozumiałe:
wszystkie słowa wpisu muszą wystąpić w nazwie drużyny (bez polskich znaków i wielkości liter)."""
import json
import re
import unicodedata
from pathlib import Path
from .config import ROOT

FILE = ROOT / "data" / "ulubione.json"


def fold(s):
    s = unicodedata.normalize("NFD", str(s or "")).replace("ł", "l").replace("Ł", "L")
    return "".join(c for c in s if not unicodedata.combining(c)).lower()


def words(s):
    return set(re.findall(r"[a-z0-9]+", fold(s)))


def load(path=None):
    path = Path(path or FILE)
    if not path.exists():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        raise ValueError(f"Błąd w {path.name}, wiersz {e.lineno}: {e.msg} (np. brak przecinka lub cudzysłowu).")
    names = data.get("druzyny", [])
    if not isinstance(names, list) or not all(isinstance(n, str) for n in names):
        raise ValueError(f'Błąd w {path.name}: "druzyny" musi być listą nazw w cudzysłowach, np. ["Arsenal", "Legia"].')
    return [n for n in names if words(n)]


def team_ids(con, path=None):
    """Id drużyn pasujących do wpisów z pliku (wpis może pasować do kilku drużyn, np. „Bayern”)."""
    wanted = [words(n) for n in load(path)]
    if not wanted:
        return set()
    out = set()
    for r in con.execute("SELECT id, name, short_name, tla FROM teams"):
        have = words(r["name"]) | words(r["short_name"]) | words(r["tla"])
        if any(w <= have for w in wanted):
            out.add(r["id"])
    return out
