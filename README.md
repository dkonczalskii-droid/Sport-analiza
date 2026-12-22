# Sport Analiza

To prywatny dashboard piłkarski dla lig europejskich: wyniki, terminarz, tabele, pogoda na stadionach, kontuzje i prognozy z modelu statystycznego.
Wszystko działa za darmo w chmurze GitHuba, a wyniki oglądasz w Safari na iPhonie lub iPadzie. Komputer nie jest potrzebny.

```
GitHub Actions (2× dziennie)
  ├─ football-data.org  → wyniki, terminarz, kluby        (darmowe, klucz)
  ├─ football-data.co.uk → pozostałe ligi (pliki CSV)     (darmowe, bez klucza)
  ├─ OpenStreetMap      → współrzędne stadionów           (darmowe, raz na klub)
  ├─ Open-Meteo         → pogoda w godzinie meczu         (darmowe, bez klucza)
  ├─ API-Football       → kontuzje / zawieszenia          (opcjonalne, klucz)
  ├─ model Poissona     → szanse 1X2, xG, over 2.5, BTTS, najbardziej prawdopodobny wynik
  └─ dashboard          → GitHub Pages (strona na telefon)
Baza SQLite → gałąź "data" w repozytorium
```

**Ligi:** Premier League, LaLiga, Serie A, Bundesliga, Ligue 1, Eredivisie, Primeira Liga, Championship, Liga Mistrzów,
Ekstraklasa, 2. Bundesliga, Süper Lig, Liga Europy i Liga Konferencji. Listę zmieniasz w pliku `data/leagues.json` (patrz „Dodawanie i usuwanie lig”).

## Uruchomienie z iPada (ok. 15 minut)

1. **Klucz do wyników.** Zarejestruj się na <https://www.football-data.org/client/register>. Token przyjdzie mailem.
2. **Konto GitHub.** Załóż konto na <https://github.com>, jeśli go nie masz.
3. **Repozytorium.** Na github.com stuknij **+ → New repository**, np. `sport-analiza`, i wgraj do niego pliki tego projektu.
4. **Sekret.** Wejdź w repozytorium **Settings → Secrets and variables → Actions → New repository secret**.
   Nazwa: `FOOTBALL_DATA_TOKEN`, wartość: token z maila.
   Opcjonalnie dodaj `APIFOOTBALL_KEY` (kontuzje, patrz niżej).
5. **Strona.** W **Settings → Pages → Build and deployment → Source** wybierz **GitHub Actions**.
6. **Pierwsze uruchomienie.** Stuknij **Actions → Codzienna aktualizacja → Run workflow**. Pierwszy przebieg trwa ok. 5 minut, bo pobiera też poprzedni sezon jako historię dla modelu.
7. **Adres strony.** Znajdziesz go w **Settings → Pages**, np. `https://twoj-login.github.io/sport-analiza/`. Otwórz go w Safari, stuknij **Udostępnij → Do ekranu początkowego**, a dashboard będzie działał jak aplikacja.
   Dostaje własną ikonę, otwiera się na pełnym ekranie bez paska Safari i działa bez internetu (pokazuje ostatnio pobrane dane). Przycisk **↻** w prawym górnym rogu wczytuje najnowszą wersję. Na iPadzie robisz to samo; mecze układają się w 2 kolumny w pionie i 3 w poziomie, a tabele lig stoją obok siebie.

Potem wszystko dzieje się samo: aktualizacja ok. 6:17 i 23:43 czasu polskiego.
Jeśli przebieg się nie uda, GitHub wyśle Ci maila.

## Co jest na dashboardzie

| Zakładka | Zawartość |
|---|---|
| **Mecze** | Najbliższe 10 dni: szanse 1/X/2, oczekiwane gole (xG), najbardziej prawdopodobny wynik, over 2.5, BTTS, pogoda (temperatura, opady, wiatr) i nieobecni zawodnicy |
| **Wyniki** | Ostatnie 10 dni, z informacją, czy typ modelu był trafiony i jak wyszedł zakład „value” |
| **Tabele** | Tabele ligowe z formą z ostatnich 5 meczów |
| **Siła** | Ranking ataku i obrony drużyn według modelu |
| **Model** | Skuteczność prognoz zapisanych przed meczem, backtest z ostatnich 12 tygodni, porównanie z kursami bukmacherów i wyniki według lig |

## Model: co robi i czego nie robi

- Każda drużyna ma siłę **ataku** i **obrony**. Do tego dochodzi przewaga własnego boiska i średnia liczba goli, **osobne dla każdej ligi**. Liczba goli to rozkład Poissona.
- Nowsze mecze ważą więcej: waga spada o połowę co 240 dni.
- Prognoza jest zapisywana **przed** meczem. Dzięki temu zakładka „Model” pokazuje uczciwą skuteczność, a nie dopasowanie do znanych już wyników.
- **Punkt odniesienia** w backteście to stałe częstości 1/X/2. Model ma sens tylko wtedy, gdy wyraźnie go bije (niższy log-loss).
- **Kursy bukmacherów** (football-data.co.uk) są pokazywane pod prognozą. To **średnia rynku** (kilkudziesięciu bukmacherów) z chwili zebrania pliku, zwykle we wtorek lub w piątek – nie Pinnacle (w sezonie 2026/27 pliki nie mają kolumn Pinnacle). Kurs zamknięcia to średnia rynku tuż przed meczem. Gdy mecz ma kursy, pasek szans pokazuje **prognozę łączoną**: model połączony z kursami, z wagą dobieraną automatycznie w backteście (pod paskiem widać też „sam model”). „Value” oznacza co najmniej **2% oczekiwanego zysku po podatku 12%** przy najlepszym świeżym (do 36 godzin) kursie polskiego bukmachera, i tylko wtedy, gdy prognoza opiera się na świeżym kursie Pinnacle. W pozostałych meczach aplikacja pokazuje „⛔ BRAK ZAKŁADU” z powodem. Zakładka „Model” pokazuje wagę, jakość prognozy łączonej, wynik zakładów value przy kilku progach (z przedziałem ufności 95% i maksymalnym spadkiem bilansu), **CLV** (czy kurs z chwili typu był lepszy od kursu zamknięcia i czy rynek „idzie za modelem”) oraz **wersje modelu** (każda prognoza ma zapisaną wersję, a historia prognoz nie jest nadpisywana).
- Model **nie uwzględnia** składów, kontuzji ani pogody. Te dane są pokazywane obok, a nie wliczane do prognozy. Model nie gwarantuje zysku z zakładów: rynek zwykle jest trudny do pobicia.

## Dodawanie i usuwanie lig (z iPhone'a)

1. Otwórz <https://github.com/dkonczalskii-droid/Sport-analiza/blob/main/data/leagues.json> i stuknij ołówek (**Edit**).
2. Na dole pliku jest lista `mozliwe_ligi`. Skopiuj z niej cały wiersz ligi, np.
   `{"code": "B1", "name": "Jupiler Pro League", "country": "be", "source": "football-data.co.uk"},`
   i wklej go na koniec listy `ligi`. Między wpisami musi być przecinek, a po ostatnim wpisie listy nie może go być.
3. Żeby usunąć ligę, skasuj jej wiersz z listy `ligi`.
4. Stuknij **Commit changes**. Liga pojawi się po najbliższej aktualizacji albo od razu po **Actions → Codzienna aktualizacja → Run workflow**.
   Jeśli w pliku jest literówka, przebieg się nie uda, a log powie po polsku, w którym wierszu jest błąd.

Skąd biorą się dane:

- `"source": "football-data.org"`: 12 rozgrywek z darmowego planu (z listy jeszcze nieużywane: Brasileirão, MŚ, EURO). Wyniki na bieżąco.
- `"source": "football-data.co.uk"`: darmowe pliki CSV dla ok. 35 lig, m.in. Ekstraklasa, 2. Bundesliga, Süper Lig, Serie B, Segunda, Ligue 2, ligi belgijska, szkocka, grecka, austriacka, szwajcarska, skandynawskie i MLS.
  Ograniczenia: wyniki pojawiają się z opóźnieniem 1–3 dni (aktualizacja w nocy z niedzieli i ze środy), terminarz obejmuje tylko najbliższą kolejkę (publikowaną we wtorki i piątki), brak Ligi Europy i Ligi Konferencji.
- `"terminarz"` (opcjonalnie, dla lig z football-data.co.uk): pełny terminarz sezonu i szybsze wyniki z drugiego darmowego źródła.
  `{"openligadb": "bl2"}` to OpenLigaDB (ligi niemieckie), `{"fixturedownload": "super-lig"}` to Fixture Download (m.in. Süper Lig, Scottish Premiership),
  a `{"thesportsdb": 4422}` to TheSportsDB (Ekstraklasa: poprzednia, bieżąca i 4 kolejne kolejki).
  Pogoda działa tylko wtedy, gdy miasto da się odczytać z nazwy klubu; inne kluby możesz dopisać do `data/venues.json`.
  Dane są udostępniane do użytku prywatnego.

- `"source": "openligadb"`: puchary europejskie z OpenLigaDB (darmowe, licencja ODbL): Liga Europy (`"openligadb": "uel{sezon}"`) i Liga Konferencji (`"uecl{sezon}"`).
  Kluby są dopasowywane do drużyn z naszych lig, więc model zna ich siłę. Kluby spoza naszych lig (np. Celtic, Salzburg) model zna tylko z meczów pucharowych, dlatego prognozy dla nich są ostrożniejsze.

## Codzienna kontrola lig

Po każdej aktualizacji sprawdzane jest, czy każda liga się pobrała, czy ma mecze w bazie i czy wyniki spływają (mecz bez wyniku ponad 5 dni po terminie).
Gdy coś jest nie tak:

- na górze aplikacji pojawia się czerwone ostrzeżenie z listą problemów,
- przebieg w **Actions** kończy się na czerwono na ostatnim kroku „Kontrola lig”, a GitHub wysyła maila. Dane i strona są wtedy już zaktualizowane, więc pozostałe ligi działają normalnie.

## Powiadomienia na telefon (opcjonalnie)

Rano (ok. 6:17) przychodzi podsumowanie dnia: mecze ulubionych drużyn z prognozą, kupon dnia i najpewniejsze typy.
Wieczorem (ok. 23:43) wyniki ulubionych i rozliczenie kuponu, a przy problemach z danymi od razu alarm.
Działa przez darmową aplikację **ntfy** (bez konta). Każde powiadomienie przychodzi najwyżej raz.

1. Zainstaluj **ntfy** z App Store.
2. W aplikacji stuknij **+**, wpisz nazwę tematu (długą i losową, np. `sa-` i kilkanaście przypadkowych liter i cyfr) i **Subscribe**.
   Nazwa działa jak hasło: kto ją zna, może czytać powiadomienia.
3. Otwórz <https://github.com/dkonczalskii-droid/Sport-analiza/settings/secrets/actions/new>.
   Nazwa: `NTFY_TOPIC`, wartość: ta sama nazwa tematu. **Add secret**.
4. Ulubione drużyny wpisz w <https://github.com/dkonczalskii-droid/Sport-analiza/edit/main/data/ulubione.json>,
   np. `"druzyny": ["Arsenal", "Legia"]`, i **Commit changes**. Gwiazdki ⭐ w aplikacji działają tylko na telefonie,
   dlatego powiadomienia biorą listę z tego pliku. Bez ulubionych rano przychodzi samo podsumowanie dnia.

Bez sekretu `NTFY_TOPIC` ten krok jest pomijany.

## Kalendarz meczów

Na stronie drużyny (dotknij nazwy klubu) jest przycisk **📅 Kalendarz** → **Subskrybuj**. Mecze tej drużyny pojawią się
w Kalendarzu iPhone'a z prognozą w opisie, a po meczu z wynikiem; kalendarz odświeża się sam.
Wszystkie ulubione drużyny z `data/ulubione.json` w jednym kalendarzu:
`webcal://dkonczalskii-droid.github.io/Sport-analiza/kalendarz/ulubione.ics` (otwórz ten adres w Safari).
Kalendarz usuniesz w **Ustawienia → Kalendarz → Konta → Subskrybowane kalendarze**.

## Kontuzje (opcjonalnie)

football-data.org nie podaje kontuzji, dlatego służy do tego API-Football (<https://www.api-football.com>).
Darmowy plan ma limit zapytań i **ograniczony dostęp do sezonów**. Przed zakupem sprawdź na stronie z cennikiem, czy obejmuje bieżący sezon.
Bez klucza ta część jest po prostu pomijana.

## Prywatność

Darmowe GitHub Pages wymaga **publicznego** repozytorium. Kod, dane i strona są wtedy widoczne dla każdego, kto zna adres. Strona ma `noindex`, więc nie trafia do Google, ale nie jest chroniona hasłem.
Jeśli potrzebujesz prawdziwej ochrony:

- **GitHub Pro** (płatny) pozwala na prywatne repozytorium, ale sama strona nadal jest publiczna;
- **Cloudflare Pages + Cloudflare Access** (darmowe do 50 osób) daje logowanie kodem z maila.

## Drobne poprawki

- **Zła pogoda dla klubu** (stadion nie został znaleziony albo trafił w złe miejsce): wpisz współrzędne do `data/venues.json`, np.
  `{"Arsenal": [51.5549, -0.1084]}`.
- **Parametry modelu** zmieniasz w `sportdata/config.py` (`MODEL_HALF_LIFE_DAYS`, `MODEL_PRIOR_MATCHES`, `MODEL_LEAGUE_PRIOR`), próg value w `sportdata/model.py` (`VALUE_EDGE`).

## Uruchomienie lokalne (gdy będziesz mieć komputer)

```bash
pip install -r requirements.txt
FOOTBALL_DATA_TOKEN=twoj_token python -m sportdata.run
python tests/test_pipeline.py     # test na danych syntetycznych, bez internetu
```

Źródła danych: [football-data.org](https://www.football-data.org), [Open-Meteo](https://open-meteo.com) (CC BY 4.0) i © współtwórcy [OpenStreetMap](https://www.openstreetmap.org/copyright).
