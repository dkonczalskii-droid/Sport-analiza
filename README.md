# Sport Analiza

To prywatny dashboard piłkarski dla lig europejskich: wyniki, terminarz, tabele, pogoda na stadionach, kontuzje i prognozy z modelu statystycznego.
Wszystko działa za darmo w chmurze GitHuba, a wyniki oglądasz w Safari na iPhonie lub iPadzie. Komputer nie jest potrzebny.

```
GitHub Actions (2× dziennie)
  ├─ football-data.org  → wyniki, terminarz, kluby        (darmowe, klucz)
  ├─ OpenStreetMap      → współrzędne stadionów           (darmowe, raz na klub)
  ├─ Open-Meteo         → pogoda w godzinie meczu         (darmowe, bez klucza)
  ├─ API-Football       → kontuzje / zawieszenia          (opcjonalne, klucz)
  ├─ model Poissona     → szanse 1X2, xG, over 2.5, BTTS, najbardziej prawdopodobny wynik
  └─ dashboard          → GitHub Pages (strona na telefon)
Baza SQLite → gałąź "data" w repozytorium
```

**Ligi:** Premier League, LaLiga, Serie A, Bundesliga, Ligue 1, Eredivisie, Primeira Liga, Championship i Liga Mistrzów.
Listę zmieniasz w `sportdata/config.py`.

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
| **Wyniki** | Ostatnie 10 dni, z informacją, czy typ modelu był trafiony |
| **Tabele** | Tabele ligowe z formą z ostatnich 5 meczów |
| **Siła** | Ranking ataku i obrony drużyn według modelu |
| **Model** | Skuteczność prognoz zapisanych przed meczem oraz backtest z ostatnich 12 tygodni |

## Model: co robi i czego nie robi

- Każda drużyna ma siłę **ataku** i **obrony**. Do tego dochodzi przewaga własnego boiska. Liczba goli to rozkład Poissona.
- Nowsze mecze ważą więcej: waga spada o połowę co 240 dni.
- Prognoza jest zapisywana **przed** meczem. Dzięki temu zakładka „Model” pokazuje uczciwą skuteczność, a nie dopasowanie do znanych już wyników.
- **Punkt odniesienia** w backteście to stałe częstości 1/X/2. Model ma sens tylko wtedy, gdy wyraźnie go bije (niższy log-loss).
- Model **nie uwzględnia** składów, kontuzji, pogody ani kursów bukmacherskich. Te dane są pokazywane obok, a nie wliczane do prognozy. Model nie gwarantuje zysku z zakładów.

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
- **Parametry modelu** zmieniasz w `sportdata/config.py` (`MODEL_HALF_LIFE_DAYS`, `MODEL_PRIOR_MATCHES`).

## Uruchomienie lokalne (gdy będziesz mieć komputer)

```bash
pip install -r requirements.txt
FOOTBALL_DATA_TOKEN=twoj_token python -m sportdata.run
python tests/test_pipeline.py     # test na danych syntetycznych, bez internetu
```

Źródła danych: [football-data.org](https://www.football-data.org), [Open-Meteo](https://open-meteo.com) (CC BY 4.0) i © współtwórcy [OpenStreetMap](https://www.openstreetmap.org/copyright).
