# Sport Analiza – kontekst dla Claude

Prywatny dashboard piłkarski (ligi europejskie): wyniki, terminarz, tabele, pogoda, kontuzje i prognozy.
Właściciel korzysta **wyłącznie z iPhone'a i iPada**: brak komputera i terminala. Instrukcje dla niego mają być
krokami w Safari na github.com (z bezpośrednimi linkami), po polsku.

## Jak to działa
- `.github/workflows/daily.yml` uruchamia się 2× dziennie (5:17 i 22:43 UTC) oraz ręcznie (Run workflow).
  Od 9.12.2026 dodatkowo 4 szybkie przebiegi `--kursy` (10:05, 12:35, 15:05, 17:05 UTC; rozpoznawane po
  `github.event.schedule`): tylko kursy 1X2 z PropLine (ok. 15 zapytań) → prognozy, value, kupon, strona; bez wyników,
  rynków dodatkowych, powiadomień i `problems.txt`. Cel: Pinnacle odczytany bliżej meczu (wcześniej 8–15 h przed).
- `python -m sportdata.run`: pobranie danych → model → prognozy → `docs/index.html` → GitHub Pages
  (https://dkonczalskii-droid.github.io/Sport-analiza/).
- Baza SQLite **nie jest w gałęzi main**. Leży na gałęzi `data` (plik `sport.db`, force-push bez historii).
  Lokalnie: `git fetch origin data && git show origin/data:sport.db > data/sport.db`.
- Aplikacja na iPhone i iPad (PWA): stałe pliki w `docs/` (commitowane: `manifest.webmanifest`, `sw.js`, `icons/`),
  generowany jest tylko `docs/index.html`. Workflow publikuje cały katalog `docs/`. Źródło ikony: `docs/icons/icon.svg`.
  Przy zmianie listy plików w `sw.js` podbij `VERSION`.
- Sekrety w GitHub Actions: `FOOTBALL_DATA_TOKEN` (wymagany), `APIFOOTBALL_KEY` (opcjonalny, kontuzje – nieustawiony),
  `PROPLINE_API_KEY` (opcjonalny, kursy polskich bukmacherów do dziennika), `ODDS_API_KEY` (opcjonalny, kursy pucharów
  z The Odds API, darmowy plan), `NTFY_TOPIC` (opcjonalny, powiadomienia).

## Źródła danych
- football-data.org v4: wyniki i terminarz, darmowy plan, limit 10 zapytań/min (w kodzie 6,5 s odstępu).
  Ligi: PL, PD, SA, BL1, FL1, DED, PPL, ELC, CL.
- football-data.co.uk (`sources/football_data_csv.py`): darmowe CSV, drugie źródło dla lig spoza darmowego planu
  (POL, D2, T1 …). Wyniki 2× w tygodniu, terminarz tylko najbliższa kolejka, brak pucharów, tylko użytek prywatny.
  Id drużyn i meczów to skrót z nazw (≥ 10^15, < 2^53), bo pliki nie mają id. Godziny w plikach: czas UK.
- Pełny terminarz dla lig z CSV (`sources/schedules.py`, pole `terminarz` w leagues.json): OpenLigaDB (bl2, ODbL)
  i Fixture Download (super-lig, scottish-premiership …). Nazwy klubów dopasowywane do nazw z CSV (`match_names`,
  ręczne wyjątki w `ALIASES`), id meczu jak w CSV. ESPN nie ma Ekstraklasy (pol.1 → 400/„League not found”).
  Ekstraklasa (od 4.12.2026): TheSportsDB (`{"thesportsdb": 4422}`, darmowy klucz „123”); na darmowym kluczu sezon
  ucięty do 15 meczów, więc `_thesportsdb` bierze kolejki od poprzedniej do +4 wokół `eventsnextleague` (7 zapytań, 2,5 s).
  Powód: plik najbliższej kolejki football-data.co.uk (`new_league_fixtures.csv`) od 1.12.2026 nie miał meczów POL
  (krok „najbliższa kolejka” = 0), a w piątek i tak przychodzi za późno na piątkowe mecze. `_norm` zamienia „ł” → „l”
  (NFKD go nie rozkłada: „Wisła” → „wisa”).
- Puchary z OpenLigaDB (`sources/cups.py`, `"source": "openligadb"`, `"openligadb": "uel{sezon}"`/`"uecl{sezon}"`):
  niemieckie nazwy („Juventus Turin”) dopasowywane do drużyn z lig krajowych (słowa nazwy/skrótu ⊆ nazwa OL,
  remis = brak; wyjątki w `cups.ALIASES`, np. „Sparta Prag” ≠ Sparta Rotterdam). Na 1.12.2026: 19/36 (EL), 11/36 (ECL).
  Reszta dostaje id `team_id("uefa", nazwa)` i herb z OpenLigaDB. Id meczu z `matchID`. `puchar: true` = bez tabeli.
- Kontrola lig (`sportdata/health.py`): błąd kroku, 0 meczów, mecz TIMED > 5 dni po terminie → `problems.txt`,
  ostrzeżenie w aplikacji i czerwony ostatni krok workflow (mail), już po zapisie danych i publikacji strony.
  Kroki dodatkowe (`health.OPTIONAL`: pogoda, geolokalizacja, kontuzje, stadiony, kursy) to tylko żółte ostrzeżenie
  w aplikacji (`warnings` w danych strony), bez czerwonego przebiegu i maila.
- Zakończony mecz (FINISHED) nie wraca do „nierozegranego”: wszystkie importy mają `WHERE matches.status != 'FINISHED' OR …`
  (3.12.2026 football-data.org oddało 8 meczów PL z 2.12 jako TIMED bez wyniku). Wynik zgubiony przez źródło można
  wpisać ręcznie w `data/korekty_wynikow.json` (`sportdata/korekty.py`, działa tylko dla meczów bez wyniku w bazie).
- Workflow najpierw uruchamia `tests/test_pipeline.py`; gdy test nie przejdzie, nic się nie publikuje.
  Aplikacja pokazuje wiek danych i żółty pasek, gdy mają ponad 18 h.
- **Lista lig: `data/leagues.json`** (lista `ligi`, pole `source`; `mozliwe_ligi` = gotowe wpisy do skopiowania).
  Właściciel edytuje ją sam na github.com, więc `config.load_leagues` zgłasza błędy po polsku.
- Wyniki na żywo (od 2.12.2026, tylko w przeglądarce, `ESPN`/`pollLive` w `dashboard_template.html`): nieoficjalne
  ESPN site API (`site.api.espn.com/apis/site/v2/sports/soccer/<slug>/scoreboard`, bez klucza, CORS „*”), co 60 s, tylko
  gdy aplikacja jest na ekranie i mecz z naszych lig zaczyna się za ≤ 10 min albo zaczął ≤ 3 h temu. 13 rozgrywek, bez
  Ekstraklasy. Dopasowanie do naszych meczów: ta sama liga, start ±30 min + nazwy (`nameScore`, słowa typu „City” po ¼),
  przy ±90 min muszą pasować obie drużyny; niedopasowane trwające mecze → osobne karty z nazwami ESPN. Nic nie trafia do bazy.
  Brak licencji – gdy ESPN przestanie odpowiadać, aplikacja pokazuje notkę i działa jak wcześniej.
- Open-Meteo: pogoda w godzinie meczu (bez klucza).
- Nominatim/OSM: współrzędne stadionów (1 zapytanie/s, wynik zapisywany w `teams`); ręczne poprawki w `data/venues.json`.
- API-Football: kontuzje (opcjonalnie).
- **Nie scrapujemy Livesport/Flashscore** (regulamin, zabezpieczenia antybotowe) – tylko oficjalne API.

## Model (`sportdata/model.py`)
- Poisson atak/obrona + przewaga gospodarza, waga meczu spada o połowę co 240 dni, prior 4 wirtualnych meczów.
- μ (średnia goli) i H (przewaga gospodarza) osobno dla każdych rozgrywek (`model.league`), ściągane do wspólnych
  z siłą `MODEL_LEAGUE_PRIOR` = 20 oczekiwanych goli; `league_prior=None` = stary model ze wspólnymi μ i H.
  Na bazie z 1.12.2026 (backtest 1081 meczów): log-loss bez zmian (0,9761 → 0,9763, szum), trafność 54,4% → 55,2%.
  Duże różnice H między ligami (Eredivisie ×1,11, 2. Bundesliga ×1,37) – mają znaczenie dla xG i Over/Under.
- Ściąganie sumy goli (od 9.12.2026, wersja 2026.12.7, `MODEL_GOALS_SHRINK` = 0,8, `PoissonModel._fit_shrink`): suma
  oczekiwanych goli T = λ_dom + λ_gość → s_L·T^0,8 (s_L tak, by średnio zgadzało się z golami rozgrywek, ściągane do wspólnej
  skali z siłą `MODEL_LEAGUE_PRIOR`), proporcja goli gospodarzy/gości bez zmian. Powód: zgłoszenie „LM zawyża gole faworytów”
  (Man United – Leipzig 4,3 xG, 1:1). Walk-forward na bazie 9.12.2026 (5468 meczów): w pucharach model NIE zawyża goli ogólnie
  (LM xG 3,51 vs 3,59), ale w meczach z najwyższą sumą tak (≥ 3,5: 4,06 vs 3,61 w pucharach, 3,89 vs 3,38 w ligach), a w najniższych
  zaniża – to zjawisko ogólne, nie pucharowe. Efekt γ = 0,8 (wszystko, 95%): O/U 2,5 −0,0046 ± 0,0014, gole −0,0079 ± 0,0018,
  1X2 −0,0003 ± 0,0004; tylko 26/27: O/U −0,0016 ± 0,0026 (szum). Backtest 26 tyg. (1806 meczów): 1X2 1,0007 → 1,0004,
  O/U model 0,6806 → 0,6771 (rynek 0,6620). Puchary osobno (450): bez istotnej różnicy. Odrzucone: tłumienie różnicy sił
  w pucharach ((atak·obrona)^β) – 1X2 w 26/27 gorszy o +0,0018 ± 0,0016; mniejsze γ (0,4–0,6) lepsze w 25/26, gorsze w 26/27.
- Kursy (`sportdata/odds.py`, tabela `odds`): z plików football-data.co.uk, także dla lig z football-data.org
  (`ODDS_DIV`: PL→E0 itd.). Drużyny z football-data.org dopasowane bez słownika nazw: „głosowanie” meczów o tym samym
  wyniku tego samego dnia ±1 (`odds.map_teams`, wynik w `team_alias`). Kurs do meczu po (liga, gospodarz, gość, dzień ±2).
  „pre” = kurs sprzed meczu, „closing” = kurs zamknięcia. Kod bierze Pinnacle (PS*), gdy jest, potem średnią (Avg*),
  potem Bet365, ale **w sezonie 2026/27 pliki nie mają kolumn Pinnacle**: w bazie 1.12.2026 pre_src i cl_src = „Avg”
  we wszystkich wierszach. Czyli „pre” = średnia rynku z chwili zebrania pliku (zwykle wtorek/piątek), „closing” =
  średnia na zamknięciu. Value: zob. niżej.
  Backtest liczy model vs kursy zamknięcia i wyniki per liga.
- Zdejmowanie marży (`model.DEVIG`, od 1.12.2026 „power”): p_i = (1/kurs_i)^k, k tak, by suma = 1; dotyczy wszystkich
  miejsc (`market_probs`, `market_probs2`: prognoza łączona, value, kupon, CLV, backtest). Proporcjonalna („mult”) zawyżała
  outsiderów. Test na archiwum football-data.co.uk 2019–26 (43 tys. meczów): log-loss średniej rynku 0,99807 → 0,99751;
  na bazie z 1.12.2026: kursy pre 0,96551 → 0,96372 (1000 meczów), w = 0,05, łączona 0,9677 → 0,9661; O/U 0,6667 → 0,6674
  (szum; na archiwum power lepszy o 0,0001). CLV „wszystkie wyniki” spadło z −6,9% do −8,7% – to zmiana miary (outsiderzy
  dostają mniejsze p), nie gorszy model. Backtest kuponu −5% → −20% (69 kuponów, 4 trafienia różnicy – szum).
- Prognoza łączona (od 1.12.2026): p ∝ p_model^w · p_rynek_pre^(1−w); w dobierane w każdym przebiegu na backteście
  (`model.fit_blend`, siatka co 0,05). Na bazie z 1.12.2026: w = 0,05 – model prawie nic nie dodaje do kursów (średniej rynku)
  (log-loss: model 0,985, kursy pre 0,968, łączona 0,968). W `predictions` p_* = prognoza łączona, m_* = sam model.
  Rynek w prognozie łączonej (od 3.12.2026, `model.market_for`, wersja 2026.12.4): najświeższy odczyt Pinnacle bez marży
  z PropLine (`pl_odds.fair_*`, nie starszy niż `PINNACLE_MAX_AGE_H` = 36 h), inaczej średnia „pre”; źródło w
  `predictions.mkt_src` (pinnacle/avg/NULL), w aplikacji „rynek: Pinnacle (świeży)”. Powód: kursy bliżej meczu są lepsze
  (backtest 3.12.2026, 1288 meczów: zamknięcie 0,9728 vs „pre” 0,9770, 95% −0,0082…−0,0003), a „pre” bywa sprzed kilku
  dni lub go nie ma (na 3.12.2026: rynek miał 1 z 217 nadchodzących meczów, z Pinnacle 67). Kurs do CLV (`odds_*`)
  dalej ze średniej „pre”; value i kupon od 2026.12.5 – zob. niżej. Historii PropLine brak → efekt oceniany na żywo po `mkt_src`.
  Od 2026.12.8 (9.12.2026): bez świeżego Pinnacle rynek = świeże (≤ 36 h) kursy polskich bukmacherów bez marży
  (`propline.consensus` → `pl_odds.plf_*`, `mkt_src = 'pl'`), dopiero potem średnia „pre”. Wiek Pinnacle liczony od
  `pl_odds.fair_at` (chwila odczytu Pinnacle; wcześniej od `updated_at`, które odświeżały same kursy PL). Powód: na żywo
  3–8.12.2026 świeży Pinnacle miało tylko 40 ze 122 rozegranych meczów (23 bez żadnego rynku: log-loss 1,21); archiwum
  20 114 meczów: liczy się świeżość, nie bukmacher (Bet365 na zamknięciu vs średnia „pre” −0,0022, 95% −0,0033…−0,0010;
  Pinnacle „pre” vs średnia „pre” −0,0001). Value i kupon dalej tylko przy `mkt_src = 'pinnacle'`.
  Backtest na archiwum (3.12.2026, 10 lig bez Ekstraklasy, VIII 2020 – I 2026, 19 821 meczów, walk-forward, w jak w produkcji;
  archiwum z mirrora github.com/huhao930422-debug/football-odds-mirror, bo football-data.co.uk jest zablokowane w chmurze):
  stara łączona (średnia pre) 0,9781, z Pinnacle PSH 0,9780, z Pinnacle zamknięcia 0,9752 (−0,0030, 95% −0,0040…−0,0019);
  świeży Pinnacle ≤ 36 h leży między nimi. Mediana w = 0 – prognoza łączona ≈ sam Pinnacle.
  Odrzucone 3.12.2026 (walk-forward 1684 mecze, parametry tylko z wcześniejszych tygodni): Dixon-Coles +0,0010 log-loss,
  przesunięcie remisu +0,0014, temperatura +0,0025, forma dom/wyjazd +0,0007, forma 5 meczów +0,0028, mecze bezpośrednie
  −0,0001, Elo +0,0016, half-life 60 dni +0,0002; na kursach rynku też nic. Remisy są skalibrowane (p(X) 23,5% vs 22,4%),
  „0 typów X” wynika z typowania najbardziej prawdopodobnego wyniku (X prawie nigdy nie jest najwyższy, nawet u rynku).
- Siły drużyn z kursów (`sportdata/sily.py`, od 10.12.2026, wersja 2026.12.9): mecz BEZ rynku (brak świeżego Pinnacle,
  kursów PL i średniej „pre”) dostaje prognozę z `MarketRatings` zamiast z modelu goli (`predictions.mkt_src = 'sily'`,
  blend_w = 0, m_* = dalej model goli). Dla rozegranych meczów z kursami (zamknięcia, inaczej „pre”; dla meczów bez plików –
  Pinnacle z PropLine) `sily.lambdas` liczy λ rynku (suma z O/U 2,5, bez O/U = średnia goli rozgrywek; podział z p(1)/(p(1)+p(2))),
  a `PoissonModel(half_life=30, prior=0,2, goals_shrink=1)` dopasowuje się do tych λ (okno 400 dni). Tylko rozgrywki z ≥ `MIN_COMP`
  = 60 meczami z kursami i drużyny z ≥ `MIN_TEAM` = 5 – puchary zostają przy modelu goli. Test 10.12.2026 na archiwum
  (2016/17–2025/26, 20 lig, 57 697 meczów, walk-forward): log-loss 1X2 1,0240 → 1,0079 (−0,0161, 95% −0,0176…−0,0145),
  trafność 48,5% → 49,9%, lepiej w 20/20 ligach i 9/9 sezonach; średnia „pre” 1,0011. Kod produkcyjny na archiwum: 1,0072 vs
  1,0230 (pokrycie 98%). Baza 10.12.2026, 14 tyg., 1091 meczów lig: 0,9862 vs 0,9988 (−0,0125 ± 0,0109), średnia „pre” 0,9807.
  Gdy kurs jest, rynek wygrywa (waga sił w mieszance = 0); mieszanie z modelem goli też waga 0. Na 10.12.2026: 64 z 207
  nadchodzących meczów (m.in. Ekstraklasa, Championship, 2. Bundesliga), puchary bez zmian (28 meczów). Odrzucone 10.12.2026:
  xG z Understat (50% gole + 50% xG −0,0033, tylko top 5 lig), historia sędziego (korelacja z odchyleniem od rynku ~0).
- Typ 1X2 i remisy (od 5.12.2026, wersja 2026.12.6, `model.pick` / `model.draw_flag`): typ = najwyższa szansa, ale **X**, gdy
  p(X) ≥ p(faworyta) − `DRAW_GAP` (6 pp); znacznik „🤝 mecz remisowy” przy p(X) ≥ `DRAW_FLAG` (30%). Prawdopodobieństwa bez zmian.
  Używane w aplikacji (karta meczu, wynik ✓/✗, sekcja „Remisy” w zakładce Model, `backtest["draws"]`, `live.x_n`…), w .ics i ntfy.
  Backtest 5.12.2026 na archiwum (mirror, 10 lig, 2019–26, 21 660 meczów, model walk-forward + Pinnacle pre, w = 0,05):
  gap 4 pp → 1,0% meczów z X, −0,01 pp trafności; 6 pp → 3,1% (ok. 6 na 200), X trafiony 31,8%, −0,10 pp (95% ±0,25–0,28 – szum);
  8 pp → 7,0%, −0,39 pp; p(X) ≥ 30% jako typ → −0,7 pp. 🤝 (górne 10% p(X)) remis w 31% vs 25% średnio; remis grany po średnim
  kursie w tych meczach −15% po podatku (nie jest to sygnał do zakładu). Gole: xG 2,77 vs faktycznie 2,78 – model nie zawyża goli
  (raport z 4.12: 2,92 vs 2,42 to 12 meczów, szum). Model zaniża p(X) o ok. 1,4 pp (23,9% vs 25,3%); korekta ×1,06 poprawia log-loss
  samego modelu o 0,0008 (2023–26), ale prognoza łączona ≈ Pinnacle, więc nie wdrożona.
  „🤝 Remisy dnia” (od 6.12.2026, tylko w przeglądarce, `drawsToday`/`drawOdds` w `dashboard_template.html`): w zakładce Dziś
  3 nierozpoczęte dzisiejsze mecze z najwyższym p(X); próg „X opłaca się od” = (1 + `value_edge`) / (0,88 × p(X)) obok najlepszego
  świeżego kursu PL (i STS); ✅ tylko przy świeżym Pinnacle w prognozie i kursie PL ≥ próg. Ten sam próg na karcie meczu z 🤝.
  Powód – test 6.12.2026 (mirror, 17 lig, 2012–26, 80 370 meczów, p(X) = Pinnacle pre bez marży, cechy uczone do VI 2020,
  test VII 2020–26): górne 10% p(X) → remis 33,6% (rynek 32,1%), górne 1% → 36,6%, top 3 dziennie w ligach aplikacji → 30%;
  ROI X po podatku (średni kurs) zawsze ujemny (−12% w górnych 10%, każdy sezon −7…−20%). Cechy ponad kurs (Under, różnica sił,
  odsetek remisów ligi, „remisowość” drużyn, końcówka sezonu/środek tabeli, AH 0, wszystko razem): Δ log-loss ≤ 0,0001 (szum).
  Ligi „remisowe” (Serie B 32%, Segunda 30%) wyceniane poprawnie. Podwójna szansa i Under w meczach z wysokim p(X): −15…−17%.
- Eliminacja (od 21.12.2026, pomysł właściciela „wyeliminujmy to, co się nie zdarzy”, `sportdata/eliminacja.py`): przy każdym meczu
  skreślony wynik 1X2 z najmniejszą szansą (prognoza łączona) → typ podwójna szansa (skreślony 1 → X2, X → 12, 2 → 1X), „pewność” = 1 − p(skreślonego)
  i trafność z archiwum dla tej grupy (`HIST`). W danych strony `pred.elim` {x, dc, p, h}, `live.elim` (na żywo vs zwykły typ, „pewne” < `SURE` 12%),
  parametry w `model.elim`. Aplikacja (tylko w przeglądarce, `elimSpan`/`elimToday`/`safeCoupon`/`elimSection` w `dashboard_template.html`):
  „✂️ Skreślam …” na karcie meczu i ✓/✗ przy wyniku, w zakładce Dziś „✂️ Pewne skreślenia dnia” (eliminacje < 12%, inaczej 3 najpewniejsze, plus gole
  z uczciwą szansą Pinnacle ≥ `GOALS_MIN` 90%: Over 0,5/1,5, Under 3,5/4,5 – z linii ≥ 90% ta z najniższą szansą), w zakładce Kupon „🛡️ Kupon pewny”
  (2–`SAFE_LEGS` typów z kursem PL z `px`, szansa ≥ 80%, każdy z innego meczu, najwyższa szansa łączna przy kursie łącznym ≥ `SAFE_MIN_ODDS` 1,30;
  niezapisywany), w zakładce Model tabela i licznik na żywo. Test 21.12.2026 (archiwum football-data.co.uk 2016/17–2025/26, 20 lig, 64 379 meczów,
  Pinnacle pre bez marży, kurs = średnia rynku złożona z 2 wyników, podatek 12%): zwykły typ 50,4% (kurs 2,00, ROI −15%), eliminacja 77,8% (kurs 1,23,
  ROI −16%); skreślony < 8% → 94,6%, 8–12% → 90,7%, 12–16% → 85,9%; ogony skalibrowane (5–8% → 6,6%); gole też (Under 4,5 przy p ≥ 90% → 92,2%).
  Kupony: 2 eliminacje p ≥ 88% → 89% trafień, kurs 1,05, ROI −18%. Kurs łączny < 1/0,88 ≈ 1,14 przegrywa nawet po trafieniu. Na żywo 1–20.12.2026
  (384 mecze): zwykły typ 51%, eliminacja 80%. Pewniejsze typy, nie przewaga – modelu i kuponu dnia nie zmienia.
- Value (od 1.12.2026, `sportdata/value.py`) = prognoza łączona × kurs odniesienia × 0,88 (podatek `TAX` 12%) − 1 ≥ `VALUE_EDGE` (2% po podatku, czyli ok. 16%
  przed: `VALUE_EDGE_GROSS`; od 2.12.2026, wcześniej 10% przed podatkiem = −3,2% po). Przy każdym nadchodzącym meczu
  `value.status` → `bet` w danych strony: „⛔ BRAK ZAKŁADU” z powodem (brak kursów / najlepsza przewaga po podatku).
  **Kurs odniesienia od 2026.12.5 (3.12.2026)** = najlepszy kurs polskiego bukmachera z PropLine (`pl_odds.pl_*`, nazwa w
  `value_bets.book`), odczyt ≤ `value.FRESH_MAX_AGE_H` = 36 h, i tylko gdy prognoza łączona ma świeży Pinnacle
  (`predictions.mkt_src = 'pinnacle'`); inaczej „BRAK ZAKŁADU” (`brak_kursow` / `brak_pinnacle`). Wcześniej = średnia rynku
  „pre” (avg_*): na archiwum prognoza ze świeżym Pinnacle × stara średnia dawała 523 „value” i +11% – złudzenie (kurs
  sprzed kilku dni, rynek już się przesunął). Sam model (bez rynku) × kurs PL dawał na bazie 3.12.2026 18 „value” na
  outsiderach (puchary bez kursów) – stąd warunek Pinnacle. Ekstraklasa i 2. Bundesliga (brak w PropLine) nie mają value.
  Backtest value (`VALUE_EDGES`) liczy dalej bez podatku i na średniej „pre” (historii PropLine nie ma). Wcześniej liczone od najlepszego kursu (MaxH…,
  best_*), który w backteście dawał +44% przy 58 zakładach, ale to szczyt wielu, często zagranicznych bukmacherów –
  zwykle niedostępny w Polsce. Typ value zapisuje się raz, przed meczem, w tabeli `value_bets` (kurs średni i najlepszy
  z tej chwili) i się nie zmienia; zakładka Model pokazuje bilans na żywo. Backtest: `value` (Max) i `value_avg`.
  Kolumny best_*/avg_* dopisuje `db.connect` (migracja).
- Over/Under 2,5: kursy P>2.5/Avg>2.5/B365>2.5 (pre), Max>2.5 (best), PC>2.5… (closing) w kolumnach ou_* tabeli `odds`;
  backtest `ou` porównuje p_over25 modelu z rynkiem, dobiera wagę łączenia i liczy value (w aplikacji tylko informacyjnie).
- Ostrzeżenia „kiedy nie ufać modelowi” (`TRUST_GAP` = 10 pp różnicy model–kursy pre, `FEW_MATCHES` = 10 meczów drużyny):
  backtest 1.12.2026 (916 meczów): przy różnicy ≥ 10 pp log-loss model 0,976 vs kursy 0,916 (217 meczów), przy zgodzie
  0,988 vs 0,984; mało danych 1,000 vs 0,989. Odrzucone w testach: Dixon-Coles (gałąź `dixon-coles`), inny half-life
  i prior, Elo jako dodatek (zysk w granicach szumu). 2.12.2026 (raport „Laboratorium Przewagi”): dni odpoczynku
  (z pucharami, 1189 meczów) i „szczęście” = gole − 0,3 × strzały celne (archiwum 48 tys., vs Pinnacle) – zysk
  ≤ 0,0003 log-loss, nieistotny po korekcie na 4 testy, 0 meczów z przewagą ≥ 13,6% potrzebną po podatku.
- Kupon dnia (`sportdata/coupon.py`, tabele `coupons` i `coupon_legs`, zakładka „Kupon”): raz dziennie (czas polski)
  `LEGS` = 3 typy o najwyższym prawdopodobieństwie z meczów dnia kuponu (od 5.12.2026; wcześniej do końca jutra,
  przez co kupon z 4.12 miał same mecze sobotnie), rynek 1X2 (prognoza łączona; O/U 2,5 wypadło
  w 2026.12.5, bo PropLine pobieramy tylko dla 1X2), p ≥ `MIN_PROB` 0,55, kurs ≥ `MIN_ODDS` 1,25, bez meczów z ⚠️
  (rozbieżność liczona wobec `model.market_for`: świeży Pinnacle albo średnia). Kurs = najlepszy świeży (≤ 36 h) kurs
  polskiego bukmachera z PropLine, bukmacher w `coupon_legs.book` (typy mogą być u różnych bukmacherów); mecz bez
  świeżego kursu PL nie trafia na kupon. Do 2026.12.4 kurs = „pre” (średnia rynku). Raz zapisany się nie zmienia;
  „none” (brak kuponu) jest ponawiany w kolejnym przebiegu. Rozliczenie w każdym przebiegu; mecz bez wyniku 3 dni po
  terminie = zwrot (kurs 1), także przy statusie przełożony/odwołany i gdy meczu chwilowo nie ma w `matches` (wtedy 3 dni
  od dnia kuponu); zwrócony typ jest rozliczany ponownie, gdy wynik się pojawi (od 22.12.2026; wcześniej zwrot był od razu
  i 19.12 oraz 21.12 przegrane kupony zapisały się jako wygrane). Backtest kuponu (`coupon.backtest`) zostaje na średniej „pre”
  z football-data.co.uk, tylko 1X2 (historii PropLine nie ma). Backtest 1.12.2026 (69 dni z kursami):
  26 trafionych przy 22,8 oczekiwanych, średni kurs 2,61, wynik −3,2 j. (−5% na kupon) – zgodnie z marżą, nie zysk.
  Kupon z jednego typu (od 9.12.2026, `MIN_LEGS` = 1): gdy zasady przepuszczają tylko jeden mecz, kupon ma jeden typ
  (wcześniej „brak kuponu”, np. 7–9.12), ale dopiero od `SINGLE_FROM_HOUR` = 15:00 czasu polskiego (przebiegi 16:05 i 18:05),
  bo kupon raz zapisany się nie zmienia, a rano świeże kursy mogą jeszcze dołożyć mecze. Backtest 9.12.2026 na archiwum
  (mirror, 10 lig, 2019–26, 1460 dni; p = Pinnacle bez marży), po podatku: obecny 2–3 typy −11,7% (kurs średni) / −4,1%
  (najlepszy), 1–3 typy −12,3% / −5,4% (szum), kupon w 85% dni zamiast 68%. Odrzucone: próg 53% (−12,5%) i 52% (−13,1%),
  gorsze przy każdym kursie; same pojedyncze typy −14,7%.
  Wszystkie rynki (od 21.12.2026, prośba właściciela „nie tylko wygrana/przegrana”, `coupon.options`): typy ze świeżym (≤ 36 h)
  kursem polskiego bukmachera – 1X2 (pl_odds), podwójna szansa, gole O/U (tylko linie x,5), obie strzelą, rożne i kartki
  (pl_props; rożne/kartki wejdą same, gdy polski bukmacher je wystawi – na 21.12.2026 w PropLine tylko Pinnacle). Kody w
  `coupon_legs.market`: 1X2, DC, BTTS, G (+ `line`), SM:rozne / SM:kartki (+ `line`), jak w Moim kuponie (`copyday`).
  Szansa: 1X2 i DC z prognozy łączonej; G/BTTS/SM = uczciwa szansa rynku (Pinnacle bez marży, inaczej para kursów PL bez
  marży), typ odpada, gdy model (Poisson z exp_*, p_btts, `markets.p_over` z `stat_predictions`) różni się o ≥ `TRUST_GAP`.
  Z meczu typ o najlepszym p × kurs (p ≥ 55%, kurs ≥ 1,25), na kupon 3 najlepsze p × kurs (wcześniej najwyższe p – przy wielu
  rynkach wybierałoby zawsze najniższy kurs). Rozliczenie: linia równa wynikowi = zwrot; rożne/kartki po `markets.by_match`,
  bez statystyk `STATS_VOID_DAYS` = 7 dni po meczu = zwrot. CLV tylko dla 1X2/OU. Backtest (`coupon.backtest`) ma historię
  kursów tylko 1X2 i O/U 2,5: na bazie 21.12.2026, 52 tyg.: stary (1X2, najwyższe p) 185 kuponów −8% (95% −25…+9%),
  nowy (1X2 + O/U 2,5, p × kurs) 212 kuponów −23% (95% −40…−7%), 63 trafione przy 73,7 oczekiwanych – oba bez przewagi.
- Mój kupon (od 5.12.2026, tylko w przeglądarce, `MY`/`myCoupon` w `dashboard_template.html`): przy nadchodzącym meczu
  przyciski 1 / X / 2 / O 2,5 / U 2,5 (zastępują wiersz kursów) dodają typ do własnego kuponu (jeden typ z meczu), pasek
  „🎟️ Mój kupon” nad menu, zakładka Kupon → „✍️ Mój kupon”. Kurs podpowiadany: najlepszy świeży kurs PL (`upcoming[].pl`
  z `value.fresh`), inaczej średnia „pre” (O/U zawsze średnia); można wpisać własny. Szansa = prognoza łączona (iloczyn),
  wypłata po podatku 12%. Zapis w localStorage `sd-mycp` (tylko to urządzenie). Rozliczenie w przeglądarce po `scores`
  w danych strony (`dashboard.SCORES_DAYS` = 60 dni: [gole, gole] albo „P”/„C” = przełożony/odwołany → zwrot); bez wyniku
  3 dni po terminie = zwrot. Wynik typu raz ustalony zostaje zapisany w telefonie.
  Od 5.12.2026 także rożne / żółte kartki / faule / strzały (Over/Under w rozwijanym „📐”, typ `SM:<rynek>`): linia jak
  w `markets` (średnia ligi w dół + 0,5), w kuponie zmieniana −/+, szansa liczona w JS z tego samego ujemnego dwumianu
  (`nbOver`, `r` w `markets.meta`), kurs zawsze wpisywany ręcznie (brak kursów). Rozliczenie po `stats` w danych strony
  (`markets.by_match`, suma obu drużyn, 60 dni); brak statystyk 7 dni po meczu = zwrot.
  Zakłady w STS (od 5.12.2026; konta STS nie da się podłączyć – brak publicznego API, logowanie hasłem łamie regulamin):
  kurs STS 1X2 z PropLine zapisywany osobno (`pl_odds.sts_*`, `upcoming[].pl.sts`), przycisk „STS x,xx” przy typie i wybór
  „Podpowiadaj kurs: najlepszy PL / STS” (`MY.pref`). Kupon z zaznaczonym „Postawiłem w STS” (`real`) i zakłady wpisane ręcznie
  (`manual`, opis + kurs + stawka, wynik zaznacza właściciel) tworzą bilans „💰 Twoje zakłady w STS”. Wypłata `payTax`:
  stawka × 0,88 × kurs, powyżej 2280 zł jeszcze −10%.
  Więcej rynków (od 5.12.2026): rozwijane „🎯 Więcej rynków” przy nadchodzącym meczu – gole O/U 0,5–4,5 (typ `G` + `line`),
  obie strzelą (`BTTS`), podwójna szansa (`DC`: 1X/12/X2), gole gospodarzy/gości O/U 0,5–2,5 (`TH`/`TA`). Szansa w JS:
  Poisson z `pred.exp_home/exp_away` (sam model, jak `p_over25`/`p_btts`), podwójna szansa z prognozy łączonej 1X2.
  Kurs: z `upcoming[].px` (rynki dodatkowe PropLine, niżej) – STS przy `MY.pref = "sts"`, inaczej najlepszy PL, inaczej
  do wpisania; Pinnacle („P”) tylko do porównania. Zielony przycisk = najlepszy kurs PL × 0,88 × uczciwa szansa Pinnacle − 1
  ≥ `value_edge` (jak dziennik „pl”, nie prognoza modelu). Linia całkowita i równy wynik = zwrot. Rożne/kartki w „📐”
  pokazują linie Pinnacle i główną linię „Pinnacle uczciwie x% (model y%)”.
- Zakład kreowany (od 10.12.2026, tylko w przeglądarce, `BB`/`bbFit`/`bbRow`/`bbToday` w `dashboard_template.html`): rozwijane
  „🧩 Zakład kreowany” przy nadchodzącym meczu – wygrana drużyny (p ≥ 35%) + pow. 1,5/2,5/3,5, pon. 3,5, czyste konto, obie strzelą,
  2+/3+ gole drużyny, różnica 2+/3+ (typ `BB`, pick = indeks w `BB`, +20 = gość). Szansa łączna z macierzy Poissona dopasowanej do
  RYNKU: λ tak, by p(1) − p(2) = prognoza łączona, a suma goli = uczciwa szansa Over Pinnacle na linii x,5 (30–70%), inaczej para O/U 2,5
  kursów PL bez marży, inaczej xG modelu. Pokazywany kurs uczciwy (1/p) i „opłaca się od” = 1/(0,88·p); kurs ze STS wpisuje się ręcznie
  (STS liczy zależność sam i dokłada marżę). W zakładce Kupon (pod kuponem dnia) „🧩 Zakłady kreowane na dziś”: mecze dnia ze świeżym rynkiem
  (`src` pinnacle/pl; ⚠️ modelu nie wyklucza, bo szanse są z kursów), progi kursu uczciwego ≥ 1,5 (p ≥ 45%) i ≥ 2,0 (p ≥ 33%), po jednym typie
  z meczu, oraz „🎲 Kupon ryzykowny” = 3 najpewniejsze z progu 1,5 (przycisk → Mój kupon). Nie zapisywane w bazie, bez bilansu.
  Powód: 10.12.2026 (same puchary) kupon dnia pusty, właściciel chciał wyższych kursów z uczciwą szansą. Bez wyniku do przerwy (brak danych o połowach).
- Aplikacja (od 1.12.2026): zakładka „Dziś” (domyślna; ulubione drużyny, dzisiejsze mecze), strona drużyny po dotknięciu
  nazwy (miejsce, siła, ostatnie mecze z `hist` w danych strony – `dashboard.HIST` = 8, najbliższe mecze), ulubione ⭐
  w localStorage (`S.fav`, filtr „Ulubione”), wyszukiwarka 🔍, wykres kalibracji w zakładce Model (`backtest.calibration`,
  przedziały co 10 pp dla modelu i kursów pre).
- CLV (`sportdata/clv.py`, od 1.12.2026): CLV = kurs wzięty × p zamknięcia bez marży − 1; „ruch rynku” = p zamknięcia −
  p przed meczem (bez marży) dla typu – czysta miara, czy rynek idzie za modelem. Backtest (`backtest["clv"]`) na
  wszystkich meczach z kursem pre i zamknięcia (okno `CLV_WEEKS` = 26 tyg., starsze tygodnie służą tylko do CLV):
  „lean” = wynik, który sam model widzi ≥ 2/5/10 pp wyżej niż rynek pre. Na bazie z 1.12.2026 (1288 meczów, 666 typów
  ≥ 5 pp): ruch rynku +0,03 pp (95%: −0,17…+0,23), kurs lepszy od zamknięcia 47% jak dla wszystkich wyników – model
  nie wyprzedza rynku. Na żywo (`clv.live`): typy value, kupony, lean z `predictions` (kurs z chwili prognozy w odds_*).
- Wirtualny dziennik (`sportdata/journal.py`, tabela `journal`, od 1.12.2026; bez pieniędzy): dwa sposoby typowania,
  zapis raz przed meczem: „shop” = najlepszy kurs (best_*) × uczciwa szansa z kursu „pre” bez marży (Pinnacle, gdy jest,
  inaczej średnia) − 1 ≥ `EDGE` 2%, kurs < `MAX_ODDS` 5; „korekta” = średnia rynku z logit-korektą remisów/outsiderów
  (`KOREKTA`, dopasowane na archiwum football-data.co.uk 2019–26) × najlepszy kurs. Rozliczenie także po podatku 12% od
  stawki (wygrana = 0,88 × kurs), CLV wobec średniej na zamknięciu. Werdykt po `DECISION_N` = 500 typach: „tak” tylko,
  gdy dolna granica CLV po podatku > 0; granica z korektą Bonferroniego na liczbę sposobów (`Z_VERDICT`, 3 → z = 2,39). Na bazie 1.12.2026 (te same reguły na historii): shop 31 typów (CLV +11,9%),
  korekta 174 typy (CLV +0,5%) – przy tym tempie 500 typów to lata (shop) / ok. rok (korekta).
- Kursy polskich bukmacherów (`sources/propline.py`, tabela `pl_odds`, od 1.12.2026): PropLine, darmowy plan 1000 zapytań/dzień,
  sekret `PROPLINE_API_KEY` (bez niego krok pomijany). STS, Fortuna PL, Superbet PL, LV BET, Totalbet + Pinnacle, 1X2,
  ok. 14 zapytań na przebieg (`SPORTS`: nasze kody → klucze The Odds API). Bez Ekstraklasy (PropLine jej nie ma). Championship: alias „soccer_efl_champ” zwraca błąd,
  działa własny klucz PropLine „soccer_championship” (`ALT_SPORTS`, od 9.12.2026; wcześniej ELC bez kursów). Nazwy
  niedopasowanych wydarzeń są w logu kroku (wyjątki dopisuje się do `propline._ALIASES`: nazwa PropLine → nazwa z bazy, np.
  „Bilbao” → „Athletic Club”, „Istanbul Basaksehir” → „Buyuksehyr”); krótkie nazwy (PSV, AZ, NEC) pasują jako osobne słowo.
  Dopasowanie: ta sama liga, start ±3 h, obie nazwy pasują (`_same`). W bazie tylko OSTATNI odczyt przed meczem
  (nadpisywany; regulamin PropLine zabrania publikowania zbiorów, a gałąź `data` jest publiczna). Dziennik: sposób „pl” =
  najlepszy kurs PL × szansa Pinnacle bez marży − 1 ≥ `EDGE`; CLV wobec ostatniego odczytu Pinnacle (2 przebiegi
  dziennie, więc przybliżenie zamknięcia). `journal.scan` = jak często najlepszy kurs PL bije uczciwą cenę (brutto i po podatku).
  Kursy PL vs uczciwe (od 11.12.2026, tylko w przeglądarce, `plEdge`/`plRow`/`plNear` w `dashboard_template.html`): przy
  nadchodzącym meczu rozwijane „🇵🇱 Kursy PL vs uczciwe” (1/X/2: kurs uczciwy Pinnacle, „opłaca się od” = (1 + `value_edge`) /
  (0,88 × p), STS, Fortuna, najlepszy PL, przewaga po podatku) i w zakładce Kupon „🇵🇱 Najbliżej value” (5 wyników z 48 h).
  Kurs Fortuny zapisywany osobno (`pl_odds.fortuna_*`, `propline.SECOND_BOOK`), uczciwe szanse w `upcoming[].pl.fair`
  (`dashboard.fresh_fair`, odczyt Pinnacle ≤ 36 h). Liczone z samej ceny Pinnacle (jak dziennik „pl”), nie z prognozy.
  Na bazie 11.12.2026 (399 wyników z PL i Pinnacle): 0 na plus po podatku, najlepszy −9,5%; LV BET najczęściej najlepszy, marża STS ok. 6,6%.
  Kursy pucharów z The Odds API (`sources/oddsapi.py`, od 11.12.2026, sekret `ODDS_API_KEY`, darmowy plan 500 kredytów/mies.):
  PropLine nie zwraca ok. 1/3 meczów LM/LE/LK. Tylko w pełnych przebiegach, 1 zapytanie (region eu, h2h = 1 kredyt) na rozgrywki,
  gdy w ciągu `DAYS` = 3 dni jest mecz bez świeżego Pinnacle (ok. 180 kredytów/mies.); poniżej `MIN_LEFT` = 20 kredytów nie pyta.
  Pinnacle → `pl_odds.fair_*` (rynek „pinnacle”), bez Pinnacle → średnia bukmacherów bez marży w `plf_*` (rynek „pl”, w aplikacji
  „świeże kursy bukmacherów”), tylko gdy PropLine nie dał kursów PL. Nazwy dopasowuje `propline.match_event`. Test 11.12.2026
  (495 meczów pucharowych): przeskalowanie sił z kursów lig na puchary −0,004 ± 0,008 (szum), korekta goli przy dużej różnicy
  sił niestabilna między sezonami – nie wdrożone.
  Rynki dodatkowe (`sources/propline_rynki.py`, tabela `pl_props`, od 5.12.2026): event odds (1 zapytanie na mecz,
  id wydarzenia w `pl_odds.event_id`), mecze z najbliższych `HOURS` = 60 h, najwyżej `MAX_CALLS` = 250 na przebieg.
  Klucze: totals, both_teams_to_score, double_chance, total_corners, total_cards (klucz odrzucony przez API – 400/422 –
  jest pomijany do końca przebiegu). Wg stron PropLine (5.12.2026) rożne i kartki mają tylko Pinnacle i bukmacherzy
  zagraniczni, nie STS/Fortuna/Superbet; fauli i strzałów meczu nie ma nikt. Uczciwa szansa: Pinnacle bez marży z pary
  Over/Under (BTTS tak/nie); podwójna szansa z uczciwego 1X2 Pinnacle. Tylko ostatni odczyt (komplet zastępuje poprzedni),
  do aplikacji tylko odczyty ≤ 36 h (`upcoming[].px`). The Odds API sprawdzone 5.12.2026: brak polskich bukmacherów.
  Sprawdzanie spójności (od 6.12.2026, `parse`): pierwszy przebieg dał w „totals” wymieszane warianty (np. u jednego
  bukmachera Over 0,5 po 1,41 i Under 0,5 po 20; Pinnacle Under 0,5 po 2,11) → zielone „value” na 138 typach. Teraz
  odpadają wyniki z `description`, kilka różnych kursów na ten sam wynik u bukmachera i pary o marży poza `MARGIN2`
  (0,995–1,15; trójka podwójnej szansy `MARGIN3` 1,98–2,35). Liczniki w logu kroku („pominięte kursy: …”).
  Przebieg 6.12 9:46: odrzucone 29, sprzeczne 721 – a i tak zostało 19 fałszywych „value” (np. Pinnacle Under 0,5 po 2–4 = zapewne
  1. połowa). Dlatego też zgodność między bukmacherami (`_consensus`): szansa Over bez marży na linii, przy ≥ 3 bukmacherach odpada
  odstający od mediany o > `AGREE` 8 pp, przy 2 rozbieżnych – obaj (licznik „niezgodne”).
- Powiadomienia (`sportdata/notify.py`, od 2.12.2026): ntfy.sh, sekret `NTFY_TOPIC` (bez niego pomijane), API JSON
  (polskie znaki w tytule). Rano (przebieg przed 12:00 PL) podsumowanie: ulubione dziś z prognozą, kupon, najpewniejsze;
  wieczorem (od 18:00) wyniki ulubionych i rozliczenie kuponu; alarm o problemach z kontroli lig (priorytet 4).
  Każde najwyżej raz dziennie (tabela `notifications`, klucz dzień + rodzaj; problemy po skrócie treści), nieudana
  wysyłka nie jest zapisywana → ponowienie. Ulubione po stronie serwera: `data/ulubione.json` (`sportdata/ulubione.py`,
  słowa wpisu ⊆ słowa nazwy/skrótu/TLA, bez polskich znaków), bo gwiazdki w aplikacji są tylko w localStorage.
- Kalendarze .ics (`sportdata/kalendarz.py`, od 2.12.2026): `docs/kalendarz/<id>.ics` dla każdej drużyny z meczami
  od 60 dni wstecz (ok. 270 plików, 2,6 MB) + `ulubione.ics`; generowane w każdym przebiegu (nie w git), przycisk
  📅 na stronie drużyny (`webcal://`, lista `cal` w danych strony). UID = `mecz-<id>`, wynik w tytule po meczu.
- Wersje modelu: `model.MODEL_VERSION` (podbijać ręcznie przy zmianie modelu, opis w `MODEL_NOTES`) + skrót kodu
  model.py/value.py i parametrów (`model.version()`). Zapisywana w `predictions.model_version`, `value_bets`,
  `coupon_legs`. Każda nowa prognoza (inna wersja/liczby/kurs) dopisywana do `prediction_log` (nic nie jest
  nadpisywane); tabela `model_versions` = od kiedy do kiedy dana wersja liczyła prognozy.
- Codzienna kontrola kalibracji (`sportdata/kalibracja.py`, od 9.12.2026): w każdym przebiegu nowa wersja modelu kontra
  poprzednia na tych samych rozegranych meczach z `prediction_log` – ostatnia prognoza starej wersji przed meczem vs
  PIERWSZA prognoza nowej (obie z chwili wdrożenia, na tych samych danych i kursach; ostatnia prognoza nowej, tuż przed
  meczem, faworyzowałaby ją świeższymi kursami). Miary: log-loss/Brier 1X2 łączonej, sam model (m_*), O/U 2,5 (sam model).
  Alarm „gorsza” przy ≥ `MIN_N` = 30 wspólnych meczach, gdy przedział Δ log-loss 1X2 albo O/U (Bonferroni na 2, z ≈ 2,24)
  jest cały > 0 → żółty pasek (`warnings`), karta w „Wersje modelu i kontrola kalibracji” (zakładka Model), ntfy raz
  dziennie (`notify.send(kal=…)`, klucz `kalibracja-<wersja>`). Każda wersja też vs kurs zamknięcia bez marży. Sekcję
  dokłada też raport trafności (project files). Uzupełnia `model.drift` (backtest: ostatnie tygodnie vs wcześniejsze).
  Na bazie 9.12.2026: 12.3→12.4 −0,005 (±0,018), 12.5→12.6 +0,0006 (±0,0015) – bez alarmu; 12.8 zbiera mecze.
- Przedziały ufności 95% i maks. drawdown (`sportdata/stats.py`): trafność (Wilson), różnica log-loss model − rynek,
  ROI value i kuponów (przybliżenie normalne), drawdown = największy spadek bilansu od szczytu.
- Symulacja sezonu (`sportdata/season.py`, od 2.12.2026): reszta sezonu każdej ligi (bez pucharów) losowana `SIMS` = 5000
  razy z rozkładu wyników modelu (`expected_goals`), stałe ziarno `SEED`. Brakujące mecze terminarza (np. Ekstraklasa
  z CSV) dokładane jako „każdy z każdym u siebie i na wyjeździe”. Wynik w `leagues[kod].sim`: średnie punkty, szansa na
  1. miejsce, czołówkę (`TOP`: 4, zaplecza 2 = awans) i spadek (`RELEGATION`: 3 lub 2, bez baraży i meczów
  bezpośrednich). Zakładka Tabele, rozwijana karta 🎲 pod tabelą. Siła drużyn traktowana jako znana → szanse nieco zbyt pewne.
- Alarm „model się psuje” (`model.drift`, od 2.12.2026): na backteście ostatnie `DRIFT_WEEKS` = 4 tygodnie vs wcześniejsze.
  „gorszy” = przewaga kursów pre nad modelem (log-loss) wzrosła, przedział 95% zmiany cały > 0; „zbyt_pewny”/„zbyt_ostrozny”
  = średnia szansa faworyta modelu poza przedziałem 95% (Wilson) jego wygranych. Alarm → żółty pasek (`warnings`,
  `dashboard.drift_warnings`) + karta w zakładce Model. Na bazie 2.12.2026: w normie (zmiana −0,001, 95%: −0,027…+0,026).
- Rożne, kartki, faule, strzały (`sportdata/markets.py`, od 2.12.2026) – **tylko informacyjnie, bez value i kuponu**
  (brak kursów na te rynki w plikach). Dane: HC/AC, HY/AY, HF/AF, HS/AS (+ HR/AR, Referee) z plików football-data.co.uk,
  zapisywane w `odds.save` → tabela `match_stats` (klucz jak `odds`), także poprzedni sezon raz jako historia (`run.fetch_all`).
  Ekstraklasa (new/POL.csv) i puchary nie mają tych kolumn → brak prognoz. Model: średnia ligi dom/wyjazd × „atak” × „obrona”
  rywala (średnie ważone, half-life 180 dni, prior 6 meczów), odchylenie od średniej ligi ściągane `alpha`, suma z ujemnego
  dwumianu `r`; parametry z archiwum 2019–23 (rożne α 0,30, kartki 0,48, faule 0,85, strzały 0,72). Test 2023–26 (20 755 meczów,
  Bonferroni na 8): log-loss Over vs średnia ligi – rożne 0,6891→0,6858, kartki 0,6533→0,6464, faule 0,6474→0,6200,
  strzały 0,6577→0,6375. Sędzia poprawia kartki (0,6346), ale w pliku jest dopiero po meczu – nie używany. Prognoza wymaga
  `MIN_TEAM` = 5 meczów obu drużyn; zapis przed meczem w `stat_predictions`. Linia Over = średnia ligi w dół + 0,5.
  Aplikacja: rozwijane „📐” przy meczu, faktyczne sumy przy wyniku, tabela backtestu (`BT_WEEKS` = 26) w zakładce Model.
- Pure Python, bez numpy.
- Prognozy zapisywane **przed** meczem (tabela `predictions`) → uczciwa ocena „na żywo”.
- Backtest kroczący (12 tygodni) vs stałe częstości 1X2.
- Pierwszy prawdziwy przebieg (30.11.2026): 4242 mecze, backtest 844 mecze, model 54% / log-loss 0,984
  vs punkt odniesienia 45% / 1,062.

## Pomysły na dalszy rozwój
- uwzględnienie kontuzji i pogody w prognozie,
- xG z danych strzałowych,
- więcej dyscyplin.

## Praca z kodem
- Test bez internetu: `python tests/test_pipeline.py` (dane syntetyczne).
- Szybki podgląd: `python -m sportdata.run --offline` (bez pobierania).
- Zmiany trafiają do `main`, a pełny przebieg testuje się w Actions → Run workflow.
