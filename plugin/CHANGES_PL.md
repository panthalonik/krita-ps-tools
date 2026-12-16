# PS Tools — natywne maski na warstwach korekcyjnych

Bazą jest ps_tools_krita_en2.zip. Ta wersja zmienia wyłącznie obsługę masek na warstwach korekcyjnych (filter layers) i Blend If na tych warstwach.

## Co się zmieniło

- Maska na warstwie korekcyjnej jest teraz zwykłą maską przezroczystości Krity. Maluje się po niej na żywo, działa Cofnij, zapisuje się w .kra bez udziału wtyczki.
- Przyczyna dawnej „dziury”: Krita nadaje warstwom filtrów tryb mieszania Copy, w którym maska wycina przezroczystość w całym obrazie. Wtyczka przełącza taką warstwę na Normal, gdy tylko ma ona widoczną maskę przezroczystości. Tryb wybrany ręcznie (inny niż Copy) nie jest ruszany.
- Usunięty stary mechanizm: maska zaznaczenia „Layer Mask”, ukryty magazyn „Blend If (...)” i kopiowanie do wbudowanej maski warstwy po zakończeniu pociągnięcia.
- Blend If na warstwie korekcyjnej działa tak samo jak na zwykłej warstwie: osobna, widoczna maska „Blend If (...)”.
- Nowa warstwa korekcyjna tworzona przy aktywnym zaznaczeniu dostaje maskę przezroczystości z tego zaznaczenia.
- Panel warstw pokazuje maskę warstwy korekcyjnej jako drugą miniaturę, tak samo jak dla zwykłych warstw.
- Co 300 ms sprawdzana jest tylko aktywna warstwa; całe drzewo jest przeglądane raz na ok. 3 s (maska upuszczona lub wklejona na inną warstwę).

## Wersja en4 — grupowanie i odświeżanie Blend If

- Ctrl+G to teraz akcja wtyczki „Group Layers (keeps clipping stacks together)”. Jeśli zaznaczona jest warstwa należąca do stosu clipping mask, grupowany jest cały stos. Wcześniej Krita wyciągała pojedyncze warstwy z ukrytej grupy „(clip)”: stos się rozpadał, a po grupie zostawał pusty wiersz o nazwie warstwy bazowej.
- Pusta grupa „(clip)” (np. po przeciągnięciu warstw myszą) jest usuwana.
- Nowa grupa zawierająca bezpośrednio warstwy korekcyjne dostaje tryb Pass Through, jak w Photoshopie — korekcje działają na wszystko pod grupą. Nie dotyczy grup z maską, grup ze stosem clipping mask ani grup, które istniały wcześniej. Tryb można wyłączyć ręcznie i wtyczka go nie przywróci.
- Auto-odświeżanie Blend If / Color Lookup / Selective Color nie polega już tylko na miniaturach 96 px. Po każdym zakończonym pociągnięciu (lub innej operacji Krity) odświeżane są warstwy zależne, które „widzą” aktywną warstwę.

Ograniczenia: odświeżenie następuje po zakończeniu pociągnięcia, nie w jego trakcie. 


## Wersja en5 — domknięcie luk w clipping maskach

- Grupowanie z menu (menu kontekstowe panelu warstw i menu główne) używa teraz tej samej akcji co Ctrl+G, więc też nie rozrywa stosów clipping mask.
- Stos, który stracił warstwę bazową (usunięta, przeciągnięta albo zgrupowana osobno), jest zwalniany jak w Photoshopie: warstwy przestają być przycięte, a ukryta grupa „(clip)” znika. Wcześniej przycięta korekcja zostawała sama w izolowanej grupie i przestawała działać.
- To samo dla grupy „(clip)”, w której została jedna warstwa (także w dokumentach otwartych z pliku).

Testy: python verification/test_groups.py (29 testów, atrapa API Krity).

## Wersja en6 — zwalnianie clipping maski z grupy

- Release Clipping Mask na przyciętej grupie nie rozwiązuje już tej grupy. Przyczyna: Quick Ungroup Krity rozwiązuje aktywny węzeł, jeśli jest on grupą, a wtyczka ustawiała zwalnianą grupę jako aktywną. Warstwy z jej środka wypadały do stosu i były przycinane pojedynczo.

## Wersja en7 — maska na grupie z korekcjami, zwijanie grup, usuwanie maski

- Maska przezroczystości na grupie Pass Through działa na warstwy korekcyjne w tej grupie (także gdy grupa jest przycięta clipping maską). Krita ignoruje maski takich grup, więc wtyczka przepisuje maskę grupy do wbudowanych masek warstw korekcyjnych w środku (moduł groupmask.py). Dzieje się to po zakończeniu pociągnięcia, nie w jego trakcie. Maska nie obejmuje zwykłych warstw malarskich w takiej grupie, a przy kilku korekcjach miękkie krawędzie maski są stosowane osobno dla każdej z nich.
- Strzałka zwijania/rozwijania działa także na grupach, które mają maskę (wcześniej klik trafiał obok, bo wiersz jest rysowany z przesunięciem o miniaturę maski).
- Nowe polecenie „Remove Transparency Mask” w menu pod prawym przyciskiem (i jako akcja do skrótu): usuwa maskę zaznaczonej warstwy lub grupy. Maski Blend If nie rusza.

Testy: python verification/test_groupmask.py (14 testów, atrapa API Krity).

## Wersja en8 — maska nie da się już wyciągnąć z warstwy

- Przyczyna: kliknięcie miniatury maski było przejmowane przez wtyczkę, ale ruch myszy już nie. Qt traktował minimalny ruch jako przeciąganie zaznaczonego elementu (świeżo zaznaczonej maski), a upuszczona między wierszami maska trafiała do grupy jako osobna pozycja.
- Ruch myszy po kliknięciu obsłużonym przez wtyczkę (miniatura maski, strzałka grupy, Alt+klik) nie rozpoczyna już przeciągania.
- Maskę można upuścić tylko NA wiersz warstwy, która nie ma jeszcze maski (przeniesienie maski na inną warstwę, jak w Photoshopie). Między wierszami, na pustym obszarze i na innej masce upuszczenie jest zablokowane.

Testy: python verification/test_maskdrag.py (10 testów z prawdziwymi widżetami Qt).

## Wersja en9 — Blend If, Color Lookup i Selective Color na żywo (Krita PS)

Dotyczy Krita PS (build z tego repozytorium). W oficjalnej Kricie wtyczka działa jak dotąd.

- Blend If jest liczony przez silnik w trakcie składania obrazu (łatka `krita/patches/0002`): dla każdego piksela z koloru warstwy („This Layer”) i z tego, co jest pod nią w danej chwili („Underlying Layer”), jak w Photoshopie. Nie ma już kopii obrazu ani przeliczania po zakończeniu pociągnięcia — malowanie pod warstwą, na niej i ruch suwaków w oknie Blend If widać od razu.
- Ustawienia zostają w nazwie maski „Blend If (...)”, więc pliki .kra są zgodne w obie strony. W Krita PS piksele tej maski są pomijane; w oficjalnej Kricie wtyczka nadal je wylicza.
- Color Lookup i Selective Color to prawdziwe warstwy filtrów (filtry C++ `pscolorlookup`, `psselectivecolor`). Krita renderuje je na żywo jak każdą inną korekcję. Tablica LUT jest zapisana w warstwie, więc plik otwiera się na innym komputerze bez pliku LUT. Takie warstwy wymagają Krita PS.
- Stare, wyliczane warstwy Color Lookup / Selective Color są przy pierwszym otwarciu dokumentu zamieniane na warstwy filtrów (nazwa, krycie, tryb mieszania, widoczność, clipping i maski zostają). Warstwa, której pliku LUT nie da się znaleźć, zostaje po staremu. Zamiana to kilka kroków w historii Cofnij.
- Zmiana ustawień korekcji z panelu Properties nie blokuje już programu pełnym przerysowaniem obrazu: warstwa filtra odświeża się sama, asynchronicznie (łatka `krita/patches/0003`).
- Auto-odświeżanie w Krita PS nie ma nic do roboty (chyba że w dokumencie została stara warstwa bez pliku LUT).

Testy: python verification/test_native.py (14 testów, atrapa API Krity); testy kerneli C++ sprawdzają teraz także format tablicy LUT tworzony przez wtyczkę.

## Wersja en10 — clipping maski w silniku, grupowanie, PSD, wydajność (Krita PS)

- Clipping maski są częścią silnika (łatka `krita/patches/0004`), jak w Photoshopie. Przełącznik Krity „Inherit Alpha” (w panelu: „Clipping Mask”) to clipping mask: warstwa jest przycięta do najbliższej nieprzyciętej warstwy pod nią w tej samej grupie. Baza i przycięte warstwy są składane osobno (przycięta warstwa korekcyjna zmienia tylko bazę), a tryb mieszania bazy działa na cały stos („Blend Clipped Layers as Group”).
- Bez ukrytych grup „(clip)”: warstwy można przesuwać, grupować, scalać i duplikować bez rozpadania stosów, a panel warstw pokazuje je jak Photoshop (podkreślona baza, wcięcie ze strzałką). Grupy „(clip)” ze starszych dokumentów są przy pierwszym otwarciu rozbierane: warstwy wracają na miejsce grupy, baza dostaje tryb mieszania, krycie i widoczność grupy (wynik wygląda tak samo). Grupa z własną maską przy bazie, która też ma maskę, zostaje (dalej wyświetla się poprawnie).
- Clip / Release to jeden krok Cofnij (polecenie Krity). Release na przyciętej warstwie zwalnia ją i przycięte warstwy nad nią, jak w PS. Można przyciąć także warstwę bazową (dołącza do stosu pod nią). Przycięta grupa przestaje być Pass Through.
- Nawyki z Photoshopa: nowa warstwa w środku stosu albo utworzona przy zaznaczonej przyciętej warstwie jest przycinana; warstwa przeciągnięta do stosu jest przycinana, przycięta przeciągnięta poza stos — zwalniana; cały stos przesunięty razem zostaje bez zmian. Ctrl+G na warstwie ze stosu grupuje cały stos. Grupy ze stosami mogą być Pass Through.
- Clipping na dole grupy (nie ma do czego przyciąć) rysuje warstwę normalnie, jak w PS.
- PSD (łatka `0005`): eksport zapisuje flagę clipping i Blend If (blending ranges), maska Blend If nie jest już eksportowana jako maska warstwy; import odczytuje clipping i Blend If z plików Photoshopa.
- Wydajność: wtyczka nie przegląda już drzewa warstw co 300 ms — clipping reaguje na zmiany zgłaszane przez panel warstw (plus kontrola co ok. 3 s), odświeżanie panelu warstw jest wstrzymywane podczas malowania i grupowane przy zmianach miniatur, auto-odświeżanie w Krita PS prawie nic nie robi, test zajętości obrazu (blokada obrazu) nie jest wykonywany bez potrzeby.

Ograniczenia: Blend If „Underlying Layer” na warstwie bazowej stosu widzi tylko stos, nie obraz pod nim. Rozbieranie grup „(clip)” to kilka kroków w historii Cofnij.

Testy: python verification/test_clipping_native.py (18 testów, atrapa API Krity).

## Wersja en11 — poprawka: Cofnij po usuwaniu warstw

- Błąd: po usunięciu kilku warstw po kolei jedno Ctrl+Z przywracało wszystkie naraz, a w historii Cofnij pojawiało się „Property changes” zamiast „Remove nodes”. Przyczyna: Krita usuwa warstwę z opóźnieniem, w tle, a wtyczka (pilnowanie clippingu) zaglądała w tym czasie do stosu warstw, widziała stan „w połowie” i przełączała clipping. Ten dodatkowy krok cofania wchodził w drogę poleceniu usuwania.
- Teraz wtyczka czeka, aż Krita skończy polecenie. Reguły „przeciągnięta do stosu / poza stos” działają tylko przy czystym przesuwaniu warstw (usunięcie ani dodanie warstwy nigdy nie przełącza clippingu), a reguła „nowa warstwa w stosie” tylko dla jednej, świeżo utworzonej warstwy — nie dla warstw przywróconych przez Cofnij.
- Szybciej: blokada osi pędzla (Shift + przeciągnięcie) w C++, pasek opcji nie przeszukuje już wszystkich widżetów Krity, panel Properties nie kopiuje tablicy LUT kilka razy na sekundę; Instant Preview domyślnie włączony (łatka `0006`).

Testy: python verification/test_clipping_native.py (21 testów).

## Wersja en12 — Cofnij po usuwaniu warstw (silnik, łatka `0007`)

- Prawdziwa przyczyna: Krita celowo łączyła operacje na warstwach wykonane w ciągu 0,75 s (usuń, duplikuj, przesuń, w górę/w dół, grupuj) w jeden krok „Remove Nodes”, który trafiał do historii dopiero ok. 2,25 s po ostatniej operacji. Szybkie Delete, Delete, Ctrl+Z przywracało więc wszystkie usunięte warstwy naraz.
- Teraz, jak w Photoshopie, każda operacja na warstwach to osobny krok Cofnij i od razu pojawia się w historii.
- Ctrl+Z / Ctrl+Shift+Z wciśnięte, gdy Krita jeszcze kończy operację albo przelicza obraz, nie jest już ignorowane: Krita czeka na koniec pracy (zwykle ułamek sekundy) i cofa dokładnie ostatni krok. Podczas malowania pędzlem i niezakończonych transformacji zostaje zachowanie Krity.

## Wersja en13 — grupy „Pass Through” jak w Photoshopie (łatka `0008`)

- Błąd: po zgrupowaniu warstw (bez tła) warstwa z Blend If znikała, a warstwy korekcyjne w grupie przestawały działać na warstwy pod grupą. Przyczyna: grupa w Kricie jest domyślnie izolowana — jej zawartość składa się na pustym płótnie, więc Blend If „widzi” pod sobą przezroczystość, a korekcje nie sięgają poza grupę.
- Teraz nowa grupa (Ctrl+G i przycisk nowej grupy) jest „Pass Through”, tak jak w Photoshopie: Blend If, clipping i warstwy korekcyjne w grupie działają tak samo jak bez niej. Quick Clipping Group zostaje izolowana. Grupy zrobione wcześniej można przełączyć ikoną Pass Through w panelu warstw.
- Wtyczka przełącza też na Pass Through nową grupę z warstwą z Blend If (wcześniej tylko z warstwami korekcyjnymi).

## Wersja en14 — clipping do grup (łatka `0009`)

- Błąd: warstwa przycięta (clipping) nad grupą Pass Through rysowała po całym obrazie zamiast tylko po zawartości grupy.
- Teraz, jak w Photoshopie: grupa Pass Through, do której coś jest przycięte (albo która sama jest przycięta), jest rysowana jako izolowana, a przycięte warstwy przycinają się do jej zawartości. Działa też dla grup w grupach (przycięcie do grupy wewnętrznej i zewnętrznej jednocześnie). Ustawienie Pass Through grupy zostaje bez zmian — po zwolnieniu clippingu grupa znowu działa jak Pass Through. Tak samo zachowuje się Photoshop: warstwy korekcyjne i Blend If w grupie, do której coś jest przycięte, działają tylko w obrębie grupy.
- Wtyczka nie wyłącza już Pass Through przy przycinaniu grupy (to był dodatkowy krok w historii Cofnij).
- Test automatyczny: clipping do grupy, do grupy w grupie, zwolnienie, ponowne przycięcie i usunięcie przyciętej warstwy.

## Wersja en15 — Blend If na grupie (łatka `0010`)

- Błąd: Blend If ustawiony na grupie (Pass Through) nie działał.
- Teraz grupa z Blend If jest rysowana jako jedna warstwa (izolowana, jak grupa z clippingiem) i cała jej zawartość jest wygaszana względem obrazu pod grupą — także dla grup w grupach. Wyłączenie Blend If (ukrycie / usunięcie maski) przywraca Pass Through.
- PSD: Blend If grupy jest zapisywany na rekordzie grupy (nie na zamykającym „</Layer group>”), a przy imporcie grupa dostaje jedną maskę Blend If.

## Wersja en16 — Camera Raw Filter i panel Color jak w Photoshopie

- **Camera Raw Filter** (filtr C++ `pscameraraw`, Krita PS): zakładki Light (Exposure, Contrast, Highlights, Shadows, Whites, Blacks, Curve parametryczna i punktowa RGB / R / G / B, przycisk Auto), Color (White balance: As Shot / Auto / Custom, Temperature, Tint, „Neutral = foreground colour”, Vibrance, Saturation, Color Mixer HSL dla 8 kolorów, Color Grading z kołem dla Shadows / Midtones / Highlights / Global, Blending, Balance), Effects (Texture, Clarity, Dehaze, Vignette ze stylami, Grain) i Detail (Sharpening z Radius / Detail / Masking, Noise Reduction, Color Noise Reduction).
  - Filter > Camera Raw Filter… (Shift+Ctrl+A; Deselect dostaje wtedy Ctrl+D jak w PS, jeśli Ctrl+D jest wolne) dodaje do warstwy maskę filtra „Camera Raw Filter” — jak Smart Filter: można ją otworzyć i zmienić później (Shift+Ctrl+A albo panel Properties). W menu warstw korekcyjnych jest też „Camera Raw…” (warstwa działająca na wszystko pod nią).
  - Okno jak Adobe Camera Raw: ciemne, po lewej podgląd (Fit / 25–400%, kółko myszy, dwuklik = Fit ↔ 100%, przeciąganie przy powiększeniu), po prawej histogram RGB, „Edit” z Auto i B&W, Profile (Color / Monochrome) i zwijane panele Light, Color, Effects, Curve, Color Mixer, Color Grading, Detail — każdy z oczkiem, które wyłącza jego efekt. Suwaki jak w Camera Raw (linia z trójkątem, pole wartości, dwuklik = 0). Na dole przed/po (\ albo P), reset, OK / Cancel. Płótno Krity też pokazuje zmiany na żywo.
  - B&W: czarno-biały z „B&W Mix” (jasność każdego z 8 kolorów); Color Grading działa dalej (tonowanie).
  - Algorytmy Adobe nie są publiczne — to bliskie odpowiedniki (guided filter, dark channel, OKLab); suwaki mają te same nazwy, zakresy i kierunki. Działa w 8/16-bit i float, z Instant Preview.
  - PSD: Photoshop nie ma warstwy korekcyjnej Camera Raw — taka warstwa zapisuje się w PSD jako piksele.
- **Panel „Color (PS)”** (Settings > Dockers): kwadraty koloru pierwszego planu i tła (pod nimi czarny/biały i zamiana), pole nasycenia/jasności i pasek odcienia. Kliknięcie aktywnego kwadratu otwiera **Color Picker** jak w Photoshopie: pole + pasek zależny od wybranego przycisku (H, S, B, R, G, B, L, a, b), new / current, pola H S B / R G B / L a b / C M Y K / #, Only Web Colors, Add to Swatches (próbki pod panelem: klik = kolor, Ctrl+klik = tło, Alt+klik = usuń). CMYK liczony prostym wzorem (bez profilu drukarskiego, więc liczby różnią się od Photoshopa).
- Testy: jądro Camera Raw (kafelki dają ten sam wynik co cały obraz, każdy suwak w dobrą stronę, brak NaN), panele z prawdziwym PyQt5, pole/pasek Color Pickera w każdym trybie, test w zbudowanej Kricie (warstwa i maska, 8 i 16 bit).

## Wersja en17 — poprawka: Camera Raw nie zmieniał obrazu

- Przyczyna: Filter > Camera Raw Filter dodaje do warstwy maskę filtra, a Krita po zmianie ustawień maski ze skryptu (FilterMask.setFilter) nie przerysowywała obrazu — dla warstw filtra robiła to już łatka `0003`, dla masek nie. Łatka `0011`: maska przerysowuje się sama (na żywo, w tle). Poziom silnika 6.
- Wtyczka w starszym buildzie odświeża wtedy cały obraz sama (wolniej, ale działa).
- Test w zbudowanej Kricie sprawdza dokładnie to: nowe ustawienia maski Camera Raw mają zmienić obraz bez ręcznego odświeżania.

## Wersja en18 — szybszy Camera Raw Filter (m.in. duplikowanie warstwy)

- Pomiar w prawdziwym oknie Krity (4096×4096, w pełni zamalowana warstwa): samo Duplicate Layer trwa ok. 0,06 s w Krita PS (oficjalna Krita trzyma obraz zajęty ok. 2,3 s przez opóźnione łączenie operacji). Wolne jest dopiero przeliczanie filtrów na nowej warstwie: kopia warstwy z maską Camera Raw przelicza cały filtr od nowa.
- Jądro Camera Raw jest 1,7–2,5× szybsze, z identycznym wynikiem (różnice < 0,0001): sumy okienkowe idą wierszami (przyjazne dla pamięci podręcznej), filtr prowadzony liczy tylko potrzebne średnie, Color Noise Reduction liczy średnie przewodnika raz dla obu kanałów, Vibrance/Saturation nie liczy już sin/cos, a każdy kolejny krok liczy tylko obszar, którego potrzebują kroki po nim (wcześniej wszystkie kroki liczyły kafel z pełnym marginesem ~170 px).
- Dotyczy też podglądu przy przesuwaniu suwaków.

## Wersja en19 — szybsze otwieranie PSD

- Pomiar otwierania dużego dokumentu (4096×4096, 7 warstw): .kra ok. 1–1,4 s, .psd 4–6,5 s — i to całe 4–6 s okno Krity stoi. Wtyczka nie dokłada tu nic istotnego.
- Przyczyna po stronie Krity: przy wczytywaniu PSD każdy piksel szedł przez wywołanie funkcji i wyszukiwanie każdego kanału w słowniku. Łatka 0012: warstwy RGB i Grayscale 8/16-bit są przepisywane całymi wierszami, z identycznym wynikiem.
- Test w zbudowanej Kricie: PSD zapisany i otwarty ponownie ma bajt w bajt te same piksele (RGB/szarość, 8/16 bit, warstwy przesunięte), a wydanie nie jest publikowane, gdy test dymny nie przejdzie (paczka zostaje wtedy do pobrania przy przebiegu).

## Wersja en20 — obrazy 16-bit (np. mapy głębi z Blendera)

- Łatka 0013: obraz 16-bit jest wyświetlany przez 8-bitowe tekstury karty graficznej, tak jak obraz 8-bit. Tekstury 16-bit (OpenGL: RGBA16, Direct3D/ANGLE: half float) to na wielu sterownikach wolna ścieżka — przy każdym pełnym odświeżeniu dużego obrazu 16-bit (otwarcie, duplikat warstwy) okno stawało na kilka sekund, a obraz 8-bit tej samej wielkości działał płynnie. Monitor i tak pokazuje 8 bitów. Nie dotyczy trybu HDR i OpenColorIO. Wpis „psTools16BitCanvasTextures=true” w kritarc przywraca zachowanie Krity.
- Łatka 0014: PNG w skali szarości bez profilu ICC jest w sRGB (tak zakłada PNG, Blender, Photoshop i przeglądarki). Krita dawała 16-bitowym szarym PNG liniowy profil (g10): obraz wyglądał za jasno, a konwersja na RGB zmieniała jego wartości. Teraz dostaje profil szarości sRGB; liniowy tylko gdy plik ma gAMA 1.0 bez znacznika sRGB. Test w zbudowanej Kricie sprawdza profil i niezmienione piksele.
- Łatka 0015: przy otwieraniu dokumentu Krita przelicza cały obraz na potrzeby ekranu w głównym wątku, kawałek po kawałku — okno stało: 4096×4096 PNG 8-bit ok. 0,6 s, 16-bit szary ok. 2–2,6 s (pomiar w prawdziwym oknie). Kawałki są teraz przeliczane równolegle na wszystkich rdzeniach.

## Wersja en35 — jeden plik (łatka `0029`)

- Wtyczka `ps_tools` jest teraz częścią Krita PS: wydanie to jeden plik `Krita-PS-…zip` (Krita + wtyczka + model AI). Wtyczka jest włączona od razu, bez importu i bez *Python Plugin Manager*.
- Kopia `ps_tools` zaimportowana kiedyś do `%APPDATA%\krita\pykrita` (np. dla oficjalnej Krity) nie zastępuje w Krita PS wersji dołączonej — Krita PS zawsze używa swojej, zgodnej z silnikiem. Oficjalna Krita dalej korzysta z zaimportowanej.

## Wersja en34 — Content-Aware Fill z AI, szybsze dodawanie korekcji (łatka `0028`)

Wymaga Krita PS z poziomem silnika 20.

- **Content-Aware Fill i Spot Healing Brush z AI.** Wypełnianie robi teraz sieć neuronowa **LaMa** (model do usuwania obiektów z otwartą licencją Apache-2.0, z zestawu modeli OpenCV). Działa lokalnie, na procesorze, przez ONNX Runtime — nic nie jest wysyłane do internetu. Ciągnie dalej balustrady, płoty, krawędzie budynków, cegły i niebo, a granica łaty się nie odcina. Pierwsze użycie w sesji wczytuje model (~1 s), każde następne to zwykle 1–3 s na nowoczesnym procesorze. Obszar wokół dziury jest liczony w rozdzielczości 512×512, więc przy bardzo dużych dziurach wynik bywa lekko miękki.
- W opcjach Spot Healing Brush jest pole **AI (LaMa)** — wyłącza AI także dla Content-Aware Fill. Bez modelu (albo z wyłączonym AI) działa klasyczny algorytm, ulepszony: liczone są dwa wypełnienia (PatchMatch oraz kopiowanie z dominujących przesunięć z podziałem grafu, He & Sun 2012) i wybierane to, które lepiej przedłuża krawędzie wchodzące w dziurę. Dzięki temu balustrada czy płot nie zamieniają się już w gładką plamę.
- **Szybsze dodawanie korekcji jedna po drugiej.** Gdy dodajesz warstwę (np. kolejną korekcję) bezpośrednio nad tą, która była ostatnio zmieniana, Krita bierze zapamiętany obraz „do tej warstwy włącznie” zamiast liczyć wszystko pod spodem od nowa. Lokalnie, 3000×2000, 8 korekcji: 1,9 s zamiast 3,7 s.

Pliki w paczce: `bin/onnxruntime.dll` (MIT), `share/krita/ps_models/lama.onnx` z licencjami.

Testy: sonda w prawdziwym oknie Krity (36 sprawdzeń), m.in. AI dostępne w paczce, Content-Aware Fill i Spot Healing z AI, wypełnienie przez balustradę (ukośne i poziome pręty przedłużone), stos korekcji dodawanych jedna po drugiej daje obraz identyczny z pełnym przeliczeniem.

## Wersja en33 — Spot Healing, Clone „Current & Below”, Quick Selection, Select and Mask (łatki `0026`, `0027`)

Wymaga Krita PS z poziomem silnika 19.

- **Spot Healing Brush** (nowe narzędzie, w grupie z Smart Patch): malujesz po skazie, a po puszczeniu przycisku miejsce wypełnia się treścią z otoczenia (ten sam silnik co Content-Aware Fill, w tle, jeden krok Cofnij). Rozmiar = rozmiar pędzla (`[` `]`). Opcja **Sample**: Current Layer / Current & Below / All Layers — z dwiema ostatnimi można retuszować na pustej warstwie nad zdjęciem, jak w Photoshopie. Aktywne zaznaczenie ogranicza poprawkę.
- **Clone / Healing „Current & Below”**: w ustawieniach pędzla klonującego (Painting Mode) nowa opcja „Clone From Current && Below” — próbkuje aktywną warstwę i wszystkie widoczne pod nią (bez warstw powyżej), także gdy malujesz na pustej warstwie. Działa z Healing. Próbkowany jest stan sprzed pociągnięcia (bez „powielania” tego, co właśnie namalowałeś); obraz jest liczony tylko tam, gdzie pędzel go potrzebuje.
- **Quick Selection Tool** (nowe narzędzie, w grupie z Object Selection i Magic Wand): malujesz po obiekcie, a zaznaczenie samo rozrasta się do jego krawędzi. Podgląd (niebieski) pokazuje się już w trakcie malowania. Po pierwszym pociągnięciu narzędzie samo dodaje do zaznaczenia (jak w Photoshopie), Alt odejmuje, Shift dodaje. Rozmiar w opcjach narzędzia i klawiszami `[` `]`. Działa podziałem grafu (kolory spod pociągnięć kontra kolory wokół), bez AI; gdy obiekt jest większy niż obszar wokół pociągnięcia, obszar się powiększa.
- **Select and Mask…** (menu Select, przycisk na pasku zaznaczenia): okno z podglądem (Overlay / On Black / On White / Black & White / On Layers) i suwakami jak w Photoshopie: **Radius** (wykrywanie krawędzi — w pasie wokół krawędzi przezroczystość każdego piksela liczona z jego koloru między kolorem obiektu a tła: włosy, futro, liście), **Smooth**, **Feather**, **Contrast**, **Shift Edge**. **Output To**: Selection / Layer Mask / New Layer with Layer Mask. Ustawienia mogą być zapamiętane.
- **Content-Aware Fill** jest też w menu Edit.

Testy: sonda w prawdziwym oknie Krity (33 sprawdzenia) — Spot Healing usuwa czerwony kwadrat z prążków (64/64 pikseli zgodnych, jeden krok Cofnij), z „Current & Below” na pustej warstwie wypełnia tylko pustą warstwę; klonowanie „Current & Below” na pustej warstwie kopiuje kolor warstwy spod spodu (bez opcji — nic); Quick Selection zaznacza czerwony kwadrat na zaszumionym tle krótkim pociągnięciem, a drugie pociągnięcie dodaje zielony kwadrat; Select and Mask z Radius 12 przesuwa zaznaczenie wychodzące 8 px poza krawędź dokładnie na granicę kolorów, Output To Layer Mask tworzy maskę i odznacza.

## Wersja en32 — szybsze malowanie pod warstwami korekcyjnymi (łatka `0025`)

Wymaga Krita PS z poziomem silnika 18.

- **Obraz pod aktywną warstwą jest zapamiętany.** Gdy malujesz na warstwie, Krita przy każdym kawałku pociągnięcia składała od nowa wszystkie warstwy pod nią. Teraz złożony obraz spod aktywnej warstwy jest trzymany w pamięci (osobno dla każdej grupy i podglądu w zmniejszeniu) i tylko kopiowany — przy wielu warstwach pod spodem malowanie jest wyraźnie lżejsze. Pamięć jest unieważniana, gdy zmieni się coś pod spodem albo przejdziesz na inną warstwę. Można wyłączyć zmienną środowiskową `KRITA_PS_BELOW_CACHE=0`.
- **Kilka korekcji jedna nad drugą liczy się w jednym przebiegu.** Levels, Curves, Hue/Saturation itd. ułożone jedna na drugiej (bez clippingu i Blend If) czytają piksele raz, przekształcają je po kolei w pamięci (z kryciem, maską i zaznaczeniem każdej z nich) i zapisują raz — zamiast odczytu i zapisu obrazu dla każdej korekcji.

Testy: sonda w prawdziwym oknie Krity (29 sprawdzeń) — pociągnięcia pędzlem na przemian na warstwie nad i pod trzema korekcjami (Invert, Levels z maską na pół obrazu, Invert z kryciem 50%) i na warstwie spodniej dają obraz identyczny piksel w piksel z pełnym przeliczeniem (0 różnic); scalony przebieg był użyty 15 razy.

## Wersja en31 — Object Selection Tool, Content-Aware Fill, koniec lagu przy dodawaniu warstw (łatka `0024`)

Wymaga Krita PS z poziomem silnika 17.

- **Object Selection Tool** (nowe narzędzie, w grupie z Magic Wand): przeciągasz prostokąt wokół obiektu, a zaznaczenie samo dopasowuje się do jego krawędzi. Działa klasycznym algorytmem GrabCut (modele kolorów obiektu i tła + podział grafu), bez AI, w osobnym wątku. Liczy na zmniejszonej kopii, a potem dopracowuje krawędź w pełnej rozdzielczości; krawędź jest lekko wygładzona. Działają zwykłe tryby zaznaczania (Shift — dodaj, Alt — odejmij) i opcja Reference: bieżąca warstwa albo wszystkie warstwy.
- **Content-Aware Fill**: nowy przycisk na pasku, który pojawia się po zaznaczeniu (ikona łatki), oraz akcja „Content-Aware Fill” (można jej przypisać skrót). Wypełnia zaznaczenie na aktywnej warstwie treścią z otoczenia: wielopoziomowy PatchMatch z głosowaniem łatek, z uwzględnieniem krawędzi i struktury. Jeden krok Cofnij. Najlepiej radzi sobie z niebem, ścianami, trawą, ziemią, gradientami i powtarzalnymi wzorami; cienkie struktury przechodzące przez wycinany obszar (np. kratka płotu) potrafi zastąpić gładkim tłem.
- **Lag przy dodawaniu warstw**: wtyczka co 0,3 s przeszukiwała całe okno w poszukiwaniu paska opcji narzędzia (dodane w en29) i pobierała aktywną warstwę, choć przy natywnych warstwach jej nie potrzebowała. Po każdej zmianie (nowa warstwa, duplikat, grupa) kosztowało to kilkaset milisekund zacięć. Teraz pasek jest zapamiętany, a pobieranie warstwy pominięte — czas pracy wtyczki po dodaniu warstwy spadł z ~0,29 s do ~0,01 s.

Testy: sonda w prawdziwym oknie Krity (28 sprawdzeń) — Object Selection zaznacza czerwony krąg na prążkowanym tle (środek i krawędź zaznaczone, tło w prostokącie i poza nim nie), Content-Aware Fill zastępuje czerwony kwadrat prążkami (256/256 pikseli zgodnych z wzorem) i cofa się jednym krokiem.

## Wersja en30 — warstwy korekcyjne bez kopii obrazu, jak w Photoshopie (łatka `0023`)

Wymaga Krita PS z poziomem silnika 16.

- **Warstwa korekcyjna nie trzyma już kopii obrazu.** Dotąd każda korekcja w Kricie przechowywała w pamięci cały obraz spod siebie, już przefiltrowany (przy 6000×4000 ok. 96 MB na warstwę), a z maską — drugą kopię. Teraz korekcja działa jak w Photoshopie: jest liczona w chwili składania obrazu, na pikselach, które są pod nią. Dotyczy korekcji „piksel po pikselu”: Levels, Curves, Brightness/Contrast, Exposure, Hue/Saturation, Color Balance, Black & White, Invert, Posterize, Threshold, Gradient Map, Color Lookup, Selective Color, Camera Raw bez Clarity/Texture. Filtry, które patrzą na sąsiednie piksele (rozmycia, wyostrzanie, Camera Raw z Clarity), dalej trzymają kopię.
- Maska, zaznaczenie wbudowane, krycie, tryb mieszania, Blend If i clipping działają jak wcześniej.
- Korekcje kolorów (Levels, Curves, Hue/Saturation…) liczą się na zwykłym buforze pikseli, bez tymczasowych warstw Krity — tworzenie tymczasowych warstw dla każdego kawałka obrazu spowalniało rysowanie i blokowało interfejs.
- Convert to Paint Layer, Merge Down, zapis do PSD (filtr bez odpowiednika w PS), Save Layer as Image i okno właściwości filtra Krity liczą piksele korekcji na żądanie.
- **Próbkowanie kolorem z pędzla** (skrót próbkowania, np. Alt w profilu Photoshopa) bierze ustawienie Sample z pipety: Current Layer / Current & Below / All Layers. Sample Size był już wspólny.
- Do porównań: zmienna środowiskowa `KRITA_PS_INPLACE=0` (albo `inPlaceAdjustmentLayers=false` w grupie `[KritaPS]` pliku kritarc) przywraca stary sposób.

Testy: sonda w prawdziwym oknie Krity (26 sprawdzeń) — korekcja bez zapisanych pikseli i z poprawnym obrazem (warstwa nad nią, zmiana warstwy pod nią, maska), korekcja z clippingiem, Convert to Paint Layer, Merge Down, próbkowanie Ctrl+klik pędzlem z Current & Below; sonda wydajności: 8 korekcji — pamięć i czas malowania nad nimi i pod nimi, w nowym i starym trybie.

## Wersja en29 — panel warstw jak w Photoshopie, Current & Below w pipecie (łatka `0022`)

Wymaga Krita PS z poziomem silnika 15.

- **Grupa nie ma już miniatury.** Wiersz grupy wygląda jak w Photoshopie: strzałka rozwijania, folder, maska grupy (jeśli jest) i nazwa. Klik w strzałkę rozwija i zwija grupę.
- **Warstwa korekcyjna ma ikonkę swojego rodzaju** zamiast miniatury z kopią obrazu: Levels, Curves, Brightness/Contrast, Exposure, Hue/Saturation, Color Balance, Black & White, Photo Filter, Invert, Posterize, Threshold, Gradient Map, Color Lookup, Selective Color; Color Fill pokazuje swój kolor. Wtyczka zapisuje rodzaj korekcji w warstwie (zapis w .kra), więc Curves i Brightness/Contrast mają różne ikonki, choć w Kricie to ten sam filtr. Warstwy zrobione wcześniej dostają ikonkę przy otwarciu dokumentu.
- Przed nazwą warstwy nie ma już ikonki typu warstwy Krity.
- **Tryb „Normal” zamiast „Copy”** w panelu warstw dla warstwy korekcyjnej. Wybranie Normal zostawia jej działanie bez zmian (tak liczy Photoshop).
- **Clear na warstwie korekcyjnej lub wypełnienia nic nie robi.** Wcześniej Krita czyściła jej wbudowane zaznaczenie i korekcja przestawała działać — zostawała „kopia obrazka”. Clear na masce takiej warstwy dalej czyści maskę.
- **Pipeta (Color Sampler): Sample „Current & Below”** — kolor z obrazu bez warstw nad bieżącą, jak w Photoshopie. Liczone tylko dla kilku pikseli pod kursorem, więc bez opóźnienia.
- **Pasek opcji pipety na górnym pasku**, jak w Photoshopie: Sample Size (Point Sample, 3 by 3 Average … 101 by 101 Average), Sample (Current Layer / Current & Below / All Layers) i Show Sampling Ring. Gdy pipeta jest aktywna, ustawienia pędzla znikają z paska i wracają po wybraniu innego narzędzia. Mechanizm jest ogólny — kolejne narzędzia mogą dostać swój pasek.

Uwaga: z ikonkami zamiast miniatur korekcje nadal liczą pełny obraz w pamięci (silnik Krity). Korekcje bez kopii obrazu to osobny, następny krok.

Testy: sonda w prawdziwym oknie Krity (24 sprawdzenia) — rodzaje wierszy (grupa / warstwa / korekcja), ikonka Levels, „Normal” przy trybie Copy, Clear na korekcji bez zmiany obrazu, pipeta: Current & Below daje kolor spod bieżącej warstwy, All Layers kolor z wierzchu, pasek pędzla znika i wraca; test dymny: rodzaj korekcji zapisany w .kra.

## Wersja en28 — nowa warstwa korekcyjna z białą maską, jeden krok Cofnij (łatka `0021`)

Wymaga Krita PS z poziomem silnika 14.

- Nowa warstwa korekcyjna (Layer > New Adjustment Layer wtyczki) od razu ma **maskę warstwy**, jak w Photoshopie. Bez zaznaczenia maska jest biała (nic nie zasłania i nie zajmuje pamięci), przy aktywnym zaznaczeniu jest nim. Można od razu malować po masce albo wkleić do niej obraz.
- Warstwa, jej tryb mieszania, clipping i maska powstają w **jednym kroku Cofnij** („New Adjustment Layer”). Wcześniej Ctrl+Z cofał najpierw piksele maski, potem samą maskę, a dopiero potem warstwę. Służy do tego nowa funkcja skryptów `Node.psAddChildNodeWithMask(child, above, maskName, pixels, x, y, w, h, undoName, blendingMode)`.
- Podgląd na karcie graficznej (en23) obejmuje też warstwę z białą, nietkniętą maską, więc nowa korekcja nadal reaguje na suwaki płynnie. Gdy maska ma już coś namalowane, Krita liczy obraz normalnie (dokładnie).

- **PSD**: Density i Feather maski warstwy oraz maska wyłączona (Disable Layer Mask) są zapisywane i odczytywane jak w Photoshopie (parametry maski w rekordzie warstwy). Wcześniej Krita gubiła je przy zapisie, a wyłączoną maskę zapisywała jako włączoną. Poprawiony też odczyt plików z Photoshopa: Krita szukała parametrów maski pod złym bitem flag.

Testy: sonda w prawdziwym oknie Krity (21 sprawdzeń) — biała maska na nowej korekcji, podgląd GPU włączony przy białej masce i wyłączony po namalowaniu czerni, maska z zaznaczenia i jedno Cofnij usuwające całą warstwę; test dymny: PSD zapisany i otwarty ponownie zachowuje Density 60 %, Feather 2,5 px i wyłączoną maskę, a bajty rekordu maski są takie jak w specyfikacji PSD.

## Wersja en27 — Density i Feather maski warstwy (łatka `0020`)

Wymaga Krita PS z poziomem silnika 13.

- **Density** (0–100 %) i **Feather** (piksele) maski warstwy, jak w panelu Properties Photoshopa. Działają na żywo podczas rysowania warstwy, a piksele maski się nie zmieniają: Density zamienia czerń maski w szarość (przy 50 % warstwa jest widoczna w połowie), Feather rozmywa krawędź maski.
- Panel **Properties** wtyczki pokazuje oba suwaki, gdy edytowana jest maska warstwy (klik w miniaturę maski). Zmiany widać od razu; po chwili bez ruchu suwaka zapisują się jako **jeden krok Cofnij**.
- Zapis w .kra (atrybuty maski `ps-mask-density`, `ps-mask-feather`). Skrypty: `Node.psMaskDensity()`, `psMaskFeather()`, `setPsMaskDensity(v, undoable=False)`, `setPsMaskFeather(v, undoable=False)`.
- PSD: Density i Feather nie są jeszcze zapisywane w pliku PSD (maska trafia tam bez nich).

Testy: sonda w prawdziwym oknie Krity (18 sprawdzeń) — Density 50 % (piksel w połowie, Cofnij/Ponów, zapis i odczyt .kra) i Feather (miękka krawędź, maska bez zmian).

## Wersja en26 — Blend If jako właściwość warstwy, wszystkie kanały naraz (łatka `0020`, poziom 12)

Wymaga Krita PS z poziomem silnika 12.

- **Blend If to właściwość warstwy**, jak Blending Options w Photoshopie — nie ma już ukrytej maski „Blend If (...)”, której nazwa niosła ustawienia.
- **Gray, Red, Green i Blue jednocześnie:** każdy kanał ma własne suwaki „This Layer” i „Underlying Layer”, a krycie piksela to iloczyn wszystkich kanałów (jak w PS). W oknie Blend If przełączenie kanału pokazuje jego ustawienia; pozostałe zostają.
- Zmiany w oknie są widoczne na żywo, OK zapisuje je jako **jeden krok Cofnij**, Cancel przywraca poprzednie. „Remove Blend If” też da się cofnąć.
- **Zapis:** w .kra jako atrybut warstwy `ps-blend-if`; w PSD wszystkie zakresy (composite gray, R, G, B) — w obie strony.
- **Starsze pliki .kra** z maskami „Blend If (...)” są przy otwarciu zamieniane na właściwość (wygląd się nie zmienia). Ukryta maska Blend If (wyłączony Blend If) zostaje bez zmian.
- Skrypty: `Node.psBlendIf()` i `Node.setPsBlendIf(text, undoable=False)`.

Testy: `python verification/test_layers_native.py` (16 testów), test dymny w zbudowanej Kricie: .kra ze starą maską otwiera się z właściwością i tym samym obrazem, dwa kanały naraz.

## Wersja en25 — panel warstw i maski jak w Photoshopie (C++, łatka `0019`)

Wymaga Krita PS z poziomem silnika 11. Obsługa warstw nie jest już nakładką wtyczki na panel Krity: to część programu (C++), bez odpytywania co 300 ms i bez dodatkowych kroków w historii Cofnij.

- **Maska warstwy to druga miniatura w wierszu warstwy**, nie osobny wiersz. Klik w miniaturę maski = edycja maski (ramka wokół miniatury), klik w miniaturę warstwy = edycja warstwy, klik w nazwę zostawia to, co było edytowane (jak w PS). Shift+klik = wyłączenie/włączenie maski (czerwony krzyżyk), Alt+klik = podgląd samej maski, Ctrl+klik = zaznaczenie z maski (z Shift dodaje, z Alt odejmuje). Przeciągnięcie miniatury maski na inną warstwę przenosi maskę (z Alt kopiuje); upuścić można tylko na warstwę bez maski. Prawy klik na miniaturze: menu maski (Wyłącz / Usuń / Zastosuj maskę warstwy — Apply Layer Mask zapisuje maskę w przezroczystości warstwy). Delete przy edytowanej masce usuwa maskę, nie warstwę.
- **Clipping jak w PS:** przycięte warstwy z wcięciem i strzałką, podkreślona nazwa bazy. Alt+klik na linii między warstwami albo Ctrl+Alt+G = Create / Release Clipping Mask (Release zwalnia też przycięte warstwy nad nią). Jeden krok Cofnij, bez blokowania okna. Quick Ungroup ma teraz Ctrl+Shift+G (jak Ungroup w PS).
- **Przesuwanie i nowe warstwy:** warstwa przeciągnięta (albo przesunięta Ctrl+[ / Ctrl+]) do środka stosu jest przycinana, przycięta wyciągnięta ze stosu — zwalniana; to część tego samego kroku Cofnij co przesunięcie (wcześniej dwa kroki i chwilowe mignięcie). Nowa warstwa w stosie albo przy aktywnej przyciętej warstwie jest przycięta; nowa warstwa przy zaznaczonej grupie trafia nad grupę. Ctrl+G grupuje cały stos clippingu.
- **Filtry i korekcje działają na maskach**, jak na czarno-białym obrazie: Levels, Curves, Invert, Threshold, Brightness/Contrast, rozmycia… (wcześniej korekcje kolorów na masce nic nie robiły). Okno filtru pokazuje histogram maski.
- **Obraz wklejony do maski zachowuje odcienie szarości:** szary 128 daje w masce 128 (wcześniej ok. 137, bo Krita liczyła jasność L* z Lab). To samo przy zamianie warstwy na maskę.
- **Maska na warstwie korekcyjnej w trybie Copy** nie robi już „dziury”: silnik składa taką warstwę jak Normal. Wtyczka nie przełącza już trybu mieszania (zapisany tryb się nie zmienia).
- Wtyczka przy poziomie 11 nie rysuje własnego wyglądu panelu, nie pilnuje clippingu, nie przejmuje skrótów Ctrl+G / Ctrl+Alt+G i nie dubluje pozycji menu — używa poleceń Krity.

Testy: `.github/workflows/layers-probe.yml` uruchamia zbudowaną Kritę z sondą (`.github/probe/layers`), która klika w panel warstw i używa akcji Krity: zwinięte maski, kliknięcia miniatur, Delete przy edytowanej masce, clipping z Cofnij, Release stosu, Alt+klik, nowe i przesuwane warstwy, Ctrl+G, filtry (Invert, Levels) na masce, warstwa zamieniona na maskę, maska na warstwie korekcyjnej, Apply Layer Mask — 16 sprawdzeń.

## Wersja en24 — Camera Raw na karcie graficznej

Wymaga Krita PS z poziomem silnika 10 (Windows).

- **Camera Raw Filter liczy się na karcie graficznej** (Direct3D 11, compute shadery). Algorytm jest ten sam co na procesorze, krok po kroku: redukcja szumu, balans bieli i ekspozycja, Dehaze, Highlights/Shadows, Clarity, Texture, krzywe, kolor, wyostrzanie, ziarno, winieta. Dotyczy warstwy i maski Camera Raw na płótnie, zapisu pliku i podglądu w oknie Camera Raw.
- **Wynik jak na procesorze:** w testach różnica to najwyżej 0,0001 (ok. 1/40 poziomu 8-bit) na 24 zestawach ustawień, przy różnych poziomach Instant Preview i przy liczeniu kafelkami.
- Używana jest karta z największą pamięcią (np. RTX). Bez karty graficznej albo gdy coś zawiedzie (brak pamięci, błąd sterownika) filtr liczy się na procesorze jak dotąd, a obraz się nie psuje.
- Shadery kompilują się przy pierwszym użyciu (ok. 0,5 s) i są zapamiętywane w `%LOCALAPPDATA%\krita-ps\shaders`; potem start trwa kilkadziesiąt milisekund.
- **Tools > Scripts > Camera Raw Filter on the GPU** włącza i wyłącza to (ustawienie `psCameraRawGpu` w kritarc: `auto` albo `off`). Okno Camera Raw pokazuje na dole, gdzie liczy się filtr, np. „GPU: NVIDIA GeForce RTX 3090 Ti” albo „CPU”.
- Testy: `tests/cameraraw_gpu_test.cpp` porównuje wersję GPU z CPU. Na Linuksie kernele są kompilowane jako C++ (ten sam kod źródłowy), na Windows działają w Direct3D 11 na WARP, bo maszyny GitHuba nie mają karty graficznej (workflow „Camera Raw GPU test”).

## Wersja en23 — podgląd warstwy korekcyjnej na karcie graficznej

Wymaga Krita PS z łatką 0018 (poziom silnika 9).

- **Suwak warstwy korekcyjnej na samej górze nie przelicza obrazu.** Przy pierwszej zmianie Krita liczy raz obraz bez tej warstwy. Potem filtr warstwy jest robiony na karcie graficznej: jako tabela kolorów 3D (33×33×33, liczona przez ten sam filtr), którą shader płótna nakłada na każdy piksel. Przeciąganie suwaka krzywych, poziomów, barwy/nasycenia albo krycia zmienia więc tylko tę tabelę, a obraz stoi. 220 ms po ostatniej zmianie Krita liczy dokładny wynik i płótno przechodzi na niego. Przełączenie następuje dopiero, gdy gotowa klatka jest na ekranie, więc nic nie mignie.
- **Kiedy działa:** warstwa korekcyjna na samej górze (nad nią nic widocznego), poza grupą, w domyślnym trybie mieszania, bez masek, stylu i przycinania, z zaznaczeniem na cały obraz, w dokumencie RGB 8-bit, na płótnie OpenGL (także Direct3D przez ANGLE), bez OCIO i bez soft proofingu. Filtry: Krzywe, Poziomy, Barwa/Nasycenie, Balans kolorów, Czarno-białe, Odwróć, Color Lookup, Selective Color. W pozostałych przypadkach wszystko działa jak w en21 (Instant Preview).
- Próg i Posteryzacja nie korzystają z tego: interpolacja tabeli rozmyłaby ich twarde progi.
- Wtyczka i testy mogą odczytać stan podglądu: `QApplication.instance().property("ps_gpu_preview")` (np. `on: Curves` albo `off: a layer above`) i `property("ps_gpu_preview_canvas")` (czy płótno to potrafi).

## Wersja en22 — szybsze otwieranie plików, clipping i nowe korekcje bez przeliczania całości

Wymaga Krita PS z łatką 0017 (poziom silnika 8).

- **Otwieranie .kra** na wszystkich rdzeniach: kafelki warstw są rozpakowywane równolegle. Zapis .kra pakuje je równolegle, a plik jest bajt w bajt taki sam.
- **Otwieranie .psd:** wiersze warstw (RLE) są dekodowane równolegle, zamiast czytać plik wiersz po wierszu. Zapis .psd kompresuje wiersze równolegle i zapisuje tabelę długości wierszy naraz. Plik wychodzi identyczny (sprawdzone sumą SHA-256).
- **Clipping (Alt+klik) i oko** z panelu warstw nie blokują okna i nie kasują kopii Instant Preview. `Node.setInheritAlpha()` sam odświeża warstwę.
- **Nowa warstwa korekcyjna** z menu wtyczki nie przelicza już całego dokumentu od zera (wcześniej było `refreshProjection()`, które blokowało okno).
- **Odpytywanie wtyczki co 300 ms** jest ok. 6× tańsze (z ~7 ms do ~1 ms). Ramka okienek bocznego paska jest zapamiętywana, zamiast przeszukiwać wszystkie okna aplikacji przy każdym ticku.

## Wersja en21 — płynność jak w Photoshopie (Instant Preview, całe klatki)

Wymaga Krita PS z łatką 0016 (poziom silnika 7). W oficjalnej Kricie wtyczka działa jak dotąd.

- **Koniec kasowania podglądu co kilka sekund.** Wtyczka sprawdzała, czy Krita jest bezczynna, przez `tryBarrierLock()` + `unlock()`. Dla Krity każde odblokowanie znaczy „skrypt mógł zmienić obraz”, więc wyrzucała zmniejszone kopie wszystkich warstw (Instant Preview). Przy następnym przesunięciu, transformacji albo pociągnięciu pędzlem musiała je najpierw przeliczyć od nowa. Teraz wtyczka używa nowego `Document.isIdle()`, które obrazu nie blokuje.
- **Suwaki korekcji jak w Photoshopie.** `setFilter()` warstwy korekcyjnej lub maski filtra uruchamia „odświeżenie” (łatka 0016). Przy oddalonym widoku najpierw liczona jest rozdzielczość ekranu, pełna rozdzielczość dochodzi w tle. Płótno pokazuje tylko gotowe klatki, nie kafelki po 512 px w trakcie liczenia (stąd było miganie). Zmiany przychodzące w czasie liczenia klatki łączą się w jedną, więc nie rośnie kolejka zaległych przeliczeń.
- **Krycie, tryb mieszania i oko** działają tak samo: w panelu Properties wtyczki i w panelu warstw Krity. Wcześniej panel warstw przy każdej zmianie kasował kopie Instant Preview, a oko dodatkowo blokowało okno do końca obliczeń. Cofanie (Ctrl+Z) działa jak dotąd.
- **Bez `refreshProjection()`** po zmianie widoczności, krycia, usunięciu warstwy i edycji ustawień filtra. Ta funkcja przeliczała cały dokument od zera i blokowała okno.
- **Camera Raw:** podgląd w oknie dialogowym liczony jest od razu z małej kopii obrazu (nowe `Filter.applyToImage()`). Podąża za suwakami i histogramem zamiast czekać, aż Krita przeliczy cały dokument w pełnej rozdzielczości. Dokładny obraz zastępuje go, gdy Krita skończy. Suwaki odświeżają podgląd także w trakcie przeciągania.

Pomiary: zobacz opis pull requesta (test „Perf probe” w prawdziwym oknie Krity, dokument 6000×4000 8 bit).

## Dokumenty ze starszej wersji

Przy pierwszym otwarciu dokumentu wtyczka zamienia „Layer Mask” (lub ukryty magazyn) na maskę przezroczystości z tą samą zawartością, przywraca pełną wbudowaną maskę warstwy i przelicza Blend If. Po zapisaniu taki dokument nie będzie poprawnie obsługiwany przez starszą wersję wtyczki — przed pierwszym użyciem zrób kopię ważnych plików .kra.

## Znane ograniczenie

Na pikselach półprzezroczystych (obraz bez pełnego tła) warstwa korekcyjna w trybie Normal lekko zwiększa krycie. Przy nieprzezroczystym tle różnicy nie ma.

## Weryfikacja

python verification/test_masks.py   — 17 testów logiki masek i migracji
python verification/test_changes.py — 6 wcześniejszych testów (harmonogram, cache, NumPy)

Testy masek działają na atrapie API Krity (verification/fake_krita.py), nie na uruchomionej Kricie. W prawdziwej Kricie potwierdzone zostało jedynie samo zachowanie maski w trybie Normal (test ręczny na warstwie Invert).

## Instalacja

Zaimportuj ZIP jako aktualizację istniejącego dodatku i uruchom Kritę ponownie.
