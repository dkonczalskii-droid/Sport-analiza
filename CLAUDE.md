# Sport Analiza – kontekst dla Claude

Dashboard piłkarski na prywatny użytek (14 rozgrywek): wyniki, terminarz, tabele, pogoda i prognozy.
Repozytorium, gałąź `data` i strona są **publiczne** – nie zapisuj w nich sekretów ani prywatnych danych.
Właściciel korzysta **wyłącznie z iPhone'a i iPada**: brak komputera i terminala. Instrukcje dla niego mają być
krokami w Safari na github.com (z bezpośrednimi linkami), po polsku.

Ten plik opisuje stan obecny. Wyniki testów, powody decyzji i szczegóły działania funkcji: `notatki/historia-modelu.md`
(duży plik – szukaj przez `grep`). **Zanim zaproponujesz lub przetestujesz zmianę modelu, sprawdź tam, czy już jej nie odrzucono.**

## Jak to działa
- `.github/workflows/daily.yml`: 2 pełne przebiegi dziennie (5:17 i 22:43 UTC) i ręcznie (Run workflow) oraz 4 szybkie
  `--kursy` (10:05, 12:35, 15:05, 17:05 UTC): tylko kursy 1X2 z PropLine → prognozy, value, kupon, strona.
  GitHub zwykle startuje harmonogram 30–90 min później, a od 27.12.2026 nawet 3–10 h (kolejka po stronie GitHuba, kod tego
  nie zmieni); ręczny start (`workflow_dispatch`) rusza od razu.
- `python -m sportdata.run`: pobranie danych → model → prognozy → `docs/index.html` → GitHub Pages
  (https://dkonczalskii-droid.github.io/Sport-analiza/).
- Baza SQLite **nie jest w gałęzi main**. Leży na gałęzi `data` (plik `sport.db`, force-push bez historii).
  Lokalnie: `git fetch origin data && git show origin/data:sport.db > data/sport.db`.
- Workflow najpierw uruchamia `tests/test_pipeline.py`; gdy test nie przejdzie, nic się nie publikuje.
- PWA: stałe pliki w `docs/` są w git (`manifest.webmanifest`, `sw.js`, `icons/`), a `docs/index.html` i `docs/kalendarz/`
  są generowane. Cały `docs/` jest publikowany. Przy zmianie listy plików w `sw.js` podbij `VERSION`.
- Sekrety w Actions: `FOOTBALL_DATA_TOKEN` (wymagany); opcjonalne `APIFOOTBALL_KEY` (kontuzje), `PROPLINE_API_KEY`
  (kursy polskich bukmacherów i Pinnacle), `ODDS_API_KEY` (kursy pucharów), `NTFY_TOPIC` (powiadomienia).

## Źródła danych
- **Lista lig: `data/leagues.json`** (`ligi`; `mozliwe_ligi` = gotowe wpisy do skopiowania). Właściciel edytuje ją sam
  na github.com, więc `config.load_leagues` zgłasza błędy po polsku.
- football-data.org v4 (PL, PD, SA, BL1, FL1, DED, PPL, ELC, CL): limit 10 zapytań/min (w kodzie 6,5 s odstępu).
- football-data.co.uk (`sources/football_data_csv.py`; POL, D2, T1 oraz kursy i statystyki lig): CSV, wyniki 2× w tygodniu,
  terminarz tylko na najbliższą kolejkę, godziny w czasie UK, tylko użytek prywatny. Id meczów i drużyn to skrót z nazw.
- Pełny terminarz lig z CSV (`sources/schedules.py`, pole `terminarz`): OpenLigaDB (D2), Fixture Download (T1),
  TheSportsDB 4422 (Ekstraklasa). Gdy Ekstraklasa znika, sprawdź w logu Actions krok „POL: terminarz sezonu (thesportsdb)”.
- Puchary EL i ECL: OpenLigaDB (`sources/cups.py`), niemieckie nazwy klubów. `puchar: true` = bez tabeli.
- Kursy: PropLine (`sources/propline.py`, `propline_rynki.py`; dotąd bez Ekstraklasy), The Odds API dla pucharów (`sources/oddsapi.py`),
  football-data.co.uk (`sportdata/odds.py`). „pre” = **średnia rynku** z chwili zebrania pliku (w sezonie 2026/27 pliki nie
  mają Pinnacle), „closing” = kurs zamknięcia. Regulamin PropLine zabrania publikowania zbiorów, a gałąź `data` jest
  publiczna, więc w bazie zostaje tylko ostatni odczyt.
- Wyjątki w nazwach klubów: `schedules.ALIASES`, `cups.ALIASES`, `propline._ALIASES`; niedopasowane nazwy są w logu kroku.
- Wyniki na żywo: nieoficjalne ESPN API, tylko w przeglądarce, bez Ekstraklasy; nic nie trafia do bazy.
- Pogoda: Open-Meteo; stadiony: Nominatim (1 zapytanie/s), poprawki w `data/venues.json`; kontuzje: API-Football.
- Mecz FINISHED nie wraca do „nierozegranego”. Zgubiony wynik wpisuje się w `data/korekty_wynikow.json`.
- Kontrola lig (`sportdata/health.py`): problem z ligą → `problems.txt`, czerwony ostatni krok i mail; kroki z
  `health.OPTIONAL` dają tylko żółte ostrzeżenie w aplikacji.
- **Nie scrapujemy Livesport/Flashscore** (regulamin, zabezpieczenia antybotowe) – tylko API i udostępnione pliki.

## Model (`sportdata/model.py`)
- Poisson atak/obrona, half-life 240 dni, μ i przewaga gospodarza osobno dla rozgrywek, suma goli ściągana do średniej (T^0,8).
- Rynek (`model.market_for`): świeży (≤ 36 h) Pinnacle bez marży → świeże kursy innych bukmacherów bez marży → średnia
  „pre”. Mecz ligowy bez rynku dostaje siły drużyn z kursów (`sportdata/sily.py`), a puchar bez rynku – sam model goli.
  Źródło w `predictions.mkt_src` (pinnacle / pl / avg / sily / NULL). Marża zdejmowana metodą potęgową.
- Prognoza łączona = p_model^w · p_rynek^(1−w), w z backtestu (blisko 0, czyli **prawie sam rynek**).
  W `predictions` p_* = prognoza łączona, m_* = sam model. Do oceny samego modelu używaj m_*.
- Typ 1X2 = najwyższa szansa, ale X, gdy remis jest ≤ 6 pp za faworytem; 🤝 przy p(X) ≥ 30%.
- ⚠️ „nie ufaj modelowi”: model różni się od rynku o ≥ 10 pp albo drużyna ma < 10 meczów w danych.
- Sam model jest gorszy od kursów zamknięcia (log-loss ok. +0,02) i żadna testowana strategia nie dała zysku po podatku.
  Nie przedstawiaj typów ani kuponów jako przewagi.
- Zmiana modelu: podbij `MODEL_VERSION`, dopisz `MODEL_NOTES`, a wynik testu do `notatki/historia-modelu.md`.
  Oceniaj log-loss wobec kursów zamknięcia. Nową wersję codziennie porównuje z poprzednią `sportdata/kalibracja.py`.
- Prognozy zapisują się **przed** meczem, a `prediction_log` nie jest nadpisywany – nie psuj tego, to podstawa uczciwej oceny.

## Value i kupony
- Value (`sportdata/value.py`): prognoza łączona × najlepszy świeży kurs PL × 0,88 (podatek 12%) − 1 ≥ 2%, tylko przy
  `mkt_src = 'pinnacle'`; inaczej „⛔ BRAK ZAKŁADU” z powodem. Typ zapisuje się raz, w `value_bets`.
- Kupon dnia (`sportdata/coupon.py`), zasady od 21.12.2026: mecze dnia kuponu, **wszystkie rynki** ze świeżym kursem PL (1X2,
  podwójna szansa, gole x,5, BTTS; rożne i kartki, gdy polski bukmacher je wystawi). Typ: p ≥ 55%, kurs ≥ 1,25, bez ⚠️.
  Z meczu najlepsze p × kurs, na kupon do 3 najlepszych; kupon z jednego typu dopiero od 15:00 czasu polskiego.
  Zapisany kupon się nie zmienia, a „none” jest ponawiany w kolejnym przebiegu. Mecz bez wyniku 3 dni po terminie = zwrot
  (rożne i kartki 7 dni), rozliczany ponownie, gdy wynik się pojawi.
- Tylko w przeglądarce (`dashboard_template.html`), bez zapisu w bazie: Mój kupon (localStorage), zakład kreowany, kupon pewny,
  kupon ryzykowny, remisy dnia, Kursy PL vs uczciwe.

## Pozostałe moduły
- `eliminacja.py` skreślanie najmniej prawdopodobnego wyniku; `markets.py` rożne, kartki, faule, strzały (prognozy bez
  Ekstraklasy i pucharów); `season.py` symulacja sezonu; `journal.py` wirtualny dziennik; `clv.py` CLV; `stats.py` przedziały
  ufności; `notify.py` ntfy; `kalendarz.py` pliki .ics; `ulubione.py` ulubione z `data/ulubione.json`.

## Praca z kodem
- Pure Python, bez numpy. Kolumny do istniejących tabel dopisuje migracja w `db.connect`.
- Test bez internetu: `python tests/test_pipeline.py` (dane syntetyczne). Podgląd: `python -m sportdata.run --offline`.
- Zmiany tylko na prośbę właściciela, przez gałąź i PR; scalenie do `main` dopiero po jego zgodzie. Pełny przebieg sprawdza się
  potem w Actions → Run workflow.
- Ten plik trzymaj krótki: zmieniła się zasada → popraw istniejący punkt, a liczby i uzasadnienie dopisz do historii.
