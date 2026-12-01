# Sport Analiza – kontekst dla Claude

Prywatny dashboard piłkarski (ligi europejskie): wyniki, terminarz, tabele, pogoda, kontuzje i prognozy.
Właściciel korzysta **wyłącznie z iPhone'a i iPada**: brak komputera i terminala. Instrukcje dla niego mają być
krokami w Safari na github.com (z bezpośrednimi linkami), po polsku.

## Jak to działa
- `.github/workflows/daily.yml` uruchamia się 2× dziennie (5:17 i 22:43 UTC) oraz ręcznie (Run workflow).
- `python -m sportdata.run`: pobranie danych → model → prognozy → `docs/index.html` → GitHub Pages
  (https://dkonczalskii-droid.github.io/Sport-analiza/).
- Baza SQLite **nie jest w gałęzi main**. Leży na gałęzi `data` (plik `sport.db`, force-push bez historii).
  Lokalnie: `git fetch origin data && git show origin/data:sport.db > data/sport.db`.
- Aplikacja na iPhone i iPad (PWA): stałe pliki w `docs/` (commitowane: `manifest.webmanifest`, `sw.js`, `icons/`),
  generowany jest tylko `docs/index.html`. Workflow publikuje cały katalog `docs/`. Źródło ikony: `docs/icons/icon.svg`.
  Przy zmianie listy plików w `sw.js` podbij `VERSION`.
- Sekrety w GitHub Actions: `FOOTBALL_DATA_TOKEN` (wymagany), `APIFOOTBALL_KEY` (opcjonalny, kontuzje – nieustawiony).

## Źródła danych
- football-data.org v4: wyniki i terminarz, darmowy plan, limit 10 zapytań/min (w kodzie 6,5 s odstępu).
  Ligi: PL, PD, SA, BL1, FL1, DED, PPL, ELC, CL.
- football-data.co.uk (`sources/football_data_csv.py`): darmowe CSV, drugie źródło dla lig spoza darmowego planu
  (POL, D2, T1 …). Wyniki 2× w tygodniu, terminarz tylko najbliższa kolejka, brak pucharów, tylko użytek prywatny.
  Id drużyn i meczów to skrót z nazw (≥ 10^15, < 2^53), bo pliki nie mają id. Godziny w plikach: czas UK.
- Pełny terminarz dla lig z CSV (`sources/schedules.py`, pole `terminarz` w leagues.json): OpenLigaDB (bl2, ODbL)
  i Fixture Download (super-lig, scottish-premiership …). Nazwy klubów dopasowywane do nazw z CSV (`match_names`,
  ręczne wyjątki w `ALIASES`), id meczu jak w CSV. Ekstraklasa nie ma darmowego, legalnego źródła pełnego terminarza
  (open-matchday bierze ją ze Soccerway – odrzucone). ESPN site API zwracało 400.
- **Lista lig: `data/leagues.json`** (lista `ligi`, pole `source`; `mozliwe_ligi` = gotowe wpisy do skopiowania).
  Właściciel edytuje ją sam na github.com, więc `config.load_leagues` zgłasza błędy po polsku.
- Open-Meteo: pogoda w godzinie meczu (bez klucza).
- Nominatim/OSM: współrzędne stadionów (1 zapytanie/s, wynik zapisywany w `teams`); ręczne poprawki w `data/venues.json`.
- API-Football: kontuzje (opcjonalnie).
- **Nie scrapujemy Livesport/Flashscore** (regulamin, zabezpieczenia antybotowe) – tylko oficjalne API.

## Model (`sportdata/model.py`)
- Poisson atak/obrona + przewaga gospodarza, waga meczu spada o połowę co 240 dni, prior 4 wirtualnych meczów.
- Pure Python, bez numpy.
- Prognozy zapisywane **przed** meczem (tabela `predictions`) → uczciwa ocena „na żywo”.
- Backtest kroczący (12 tygodni) vs stałe częstości 1X2.
- Pierwszy prawdziwy przebieg (30.11.2026): 4242 mecze, backtest 844 mecze, model 54% / log-loss 0,984
  vs punkt odniesienia 45% / 1,062.

## Pomysły na dalszy rozwój
- kursy bukmacherskie do porównania z modelem (value),
- uwzględnienie kontuzji i pogody w prognozie,
- korekta Dixona-Colesa dla niskich wyników, xG z danych strzałowych,
- więcej dyscyplin.

## Praca z kodem
- Test bez internetu: `python tests/test_pipeline.py` (dane syntetyczne).
- Szybki podgląd: `python -m sportdata.run --offline` (bez pobierania).
- Zmiany trafiają do `main`, a pełny przebieg testuje się w Actions → Run workflow.
