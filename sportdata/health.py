"""Codzienna kontrola lig: czy każda liga się pobrała, ma mecze i dostaje wyniki.
Problemy trafiają do: logu, podsumowania przebiegu w GitHub Actions, ostrzeżenia na dashboardzie
i pliku problems.txt. Ostatni krok workflow kończy się błędem, gdy plik nie jest pusty,
więc GitHub wysyła maila. Dane i strona są wtedy już zapisane.

Kroki dodatkowe (pogoda, stadiony, kontuzje, kursy) nie psują przebiegu: ich awaria to tylko ostrzeżenie
w aplikacji i w podsumowaniu, bez maila – zwykle to chwilowy brak odpowiedzi serwera."""
import os
from datetime import timedelta
from .config import LEAGUES, ROOT, iso

PROBLEMS_FILE = ROOT / "problems.txt"
OPTIONAL = ("pogoda", "geolokalizacja", "kontuzje", "stadiony", "kursy", "kalendarz", "powiadomienia")   # awaria = ostrzeżenie, nie błąd
STALE_DAYS = 5   # mecz bez wyniku tyle dni po terminie = wyniki nie spływają (CSV ma do 3 dni opóźnienia)


def optional(step):
    return any(w in step for w in OPTIONAL)


def check(con, failed_steps, now, season):
    """failed_steps: nazwy kroków, które rzuciły wyjątek (np. "POL: wyniki (football-data.co.uk)").
    Zwraca (problemy, ostrzeżenia): problemy kończą przebieg na czerwono, ostrzeżenia tylko widać w aplikacji."""
    problems, warnings = [], []
    warnings += [f"Krok „{s}” nie udał się (dane dodatkowe, spróbuję w następnej aktualizacji)"
                 for s in failed_steps if optional(s)]
    failed_steps = [s for s in failed_steps if not optional(s)]
    for code, lg in LEAGUES.items():
        name = f"{lg['name']} ({code})"
        fails = [s for s in failed_steps if s.split(":")[0] == code]
        if fails:
            problems.append(f"{name}: nie udało się pobrać – {'; '.join(fails)}")
        n = con.execute("SELECT COUNT(*) FROM matches WHERE competition=? AND season>=?",
                        (code, season - 1)).fetchone()[0]
        if n == 0:
            problems.append(f"{name}: brak meczów w bazie (sprawdź kod ligi w data/leagues.json)")
            continue
        stale = con.execute("""SELECT COUNT(*) FROM matches WHERE competition=? AND status IN ('SCHEDULED','TIMED')
                               AND utc_date < ?""", (code, iso(now - timedelta(days=STALE_DAYS)))).fetchone()[0]
        if stale:
            problems.append(f"{name}: mecze bez wyniku ponad {STALE_DAYS} dni po terminie ({stale})")
    for s in failed_steps:   # kroki wspólne (pogoda, kursy …) – też warto wiedzieć
        if s.split(":")[0] not in LEAGUES:
            problems.append(f"Krok „{s}” nie udał się")
    return problems, warnings


def report(problems, warnings=()):
    PROBLEMS_FILE.write_text("".join(p + "\n" for p in problems), encoding="utf-8")
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as f:
            f.write("## Kontrola lig\n\n")
            f.write("".join(f"- ❌ {p}\n" for p in problems) if problems else "Wszystkie ligi OK ✅\n")
            f.write("".join(f"- ⚠️ {w}\n" for w in warnings))
    for p in problems:
        print(f"  ✗ {p}")
    for w in warnings:
        print(f"  ⚠ {w}")
    out = f"{len(problems)} problemów" if problems else "wszystkie ligi OK"
    return out + (f", {len(warnings)} ostrzeżeń" if warnings else "")
