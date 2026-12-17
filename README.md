# Krita PS

Krita 5.3.4.1 z narzędziami w stylu Photoshopa: wtyczka `ps_tools` (panel
warstw, clipping maski, maski, Blend If, warstwy korekcyjne) oraz zmiany w C++
(prawdziwe filtry Color Lookup, Selective Color, Camera Raw Filter (zakładki
Light, Color, Effects, Detail); panel Color i Color Picker jak w Photoshopie;
Blend If liczony przez silnik
na żywo; clipping maski jak w Photoshopie w silniku; maski na grupach Pass
Through; clipping i Blend If w plikach PSD; poprawki silnika).

W Krita PS zmiany ustawień warstw korekcyjnych, krycia, trybu mieszania i
widoczności (z panelu Properties wtyczki i z panelu warstw Krity) są pokazywane
jak w Photoshopie: przy oddalonym widoku najpierw w rozdzielczości ekranu
(Instant Preview), pełna rozdzielczość dochodzi w tle, a płótno pokazuje tylko
gotowe klatki. Warstwę korekcyjną na samej górze karta graficzna pokazuje od
razu podczas przeciągania suwaka, a dokładny wynik dochodzi chwilę po puszczeniu.
Podgląd okna Camera Raw podąża za suwakami, a sam filtr Camera Raw liczy się na
karcie graficznej (Windows, Direct3D 11). Pliki .kra i .psd otwierają się i
zapisują na wszystkich rdzeniach procesora.

W Krita PS panel warstw działa jak w Photoshopie: maska warstwy jest drugą
miniaturą w wierszu warstwy (klik / Shift / Alt / Ctrl+klik jak w PS),
przycięte warstwy mają wcięcie i strzałkę, Alt+klik między warstwami albo
Ctrl+Alt+G tworzy / zwalnia clipping, a przesuwane i nowe warstwy dołączają do
stosu clippingu lub z niego wychodzą w tym samym kroku Cofnij. Filtry i
korekcje (Levels, Curves…) działają na maskach, a obraz wklejony do maski
zachowuje odcienie szarości. Blend If jest właściwością warstwy, z ustawieniami
Gray, Red, Green i Blue jednocześnie, jak Blending Options w Photoshopie, a
maska warstwy ma Density i Feather (panel Properties). Nowa warstwa
korekcyjna od razu ma białą maskę (albo maskę z zaznaczenia), a jej
utworzenie to jeden krok Cofnij. Grupy nie mają miniatury (strzałka, folder,
maska, nazwa), a warstwy korekcyjne mają ikonkę swojego rodzaju. Pipeta ma
„Current & Below” i swój pasek opcji na górnym pasku, jak w Photoshopie.
Warstwy korekcyjne nie trzymają kopii obrazu — są liczone przy składaniu
obrazu, jak w Photoshopie. Jest Object Selection Tool i Content-Aware Fill
(przycisk na pasku zaznaczenia). Obraz pod aktywną warstwą jest zapamiętany
między pociągnięciami, a kilka korekcji jedna nad drugą liczy się w jednym
przebiegu. Są też Spot Healing Brush (z „Current & Below”), klonowanie
„Current & Below”, Quick Selection Tool (z trybem lasso w Object Selection)
i Select and Mask. Content-Aware Fill i Spot Healing używają lokalnego modelu
AI Big-LaMa w pełnej rozdzielczości (ONNX Runtime, na karcie graficznej przez
DirectML, bez karty na procesorze), z dopasowaniem kolorów i ziarna do
otoczenia. Przycisk „Remove” na pasku zaznaczenia usuwa zaznaczony obiekt i
wypełnia miejsce po nim. Generative Fill (Edit › Generative Fill… i przycisk na
pasku zaznaczenia) maluje zaznaczenie według opisu po angielsku (pusty opis:
dokończenie otoczenia) modelem SDXL (RealVisXL V4.0 inpainting, CreativeML
Open RAIL++-M) na karcie graficznej, z postępem w procentach (model maluje
w ok. 1 MP; przy dużym obszarze ostry detal w pełnej rozdzielczości
dokładają łatki z samego zdjęcia, prowadzone kształtami z modelu - jak przy
Content-Aware Fill); ok. 7 GB pobiera
się raz, przy pierwszym uruchomieniu Kriti (okno z postępem). Każde kolejne
użycie daje inny wariant. Bez karty graficznej (albo bez pobranego modelu)
zaznaczenie wypełnia Content-Aware Fill. Content-Aware Fill i Remove biorą obraz z aktywnej
warstwy i wszystkiego pod nią (Edit › Content-Aware Fill Sample: Current Layer
albo Current & Below) i kładą wynik na nowej warstwie nad aktywną, bez
scalania i bez zmian w istniejących warstwach. Crop przyciąga się do krawędzi obrazu i warstw
(najmocniej do prostokątnych wklejonych obrazów; Ctrl wyłącza). Warstwa
korekcyjna Clarity / Dehaze (Clarity, Dehaze, Texture) liczy się na żywo jak
Camera Raw, a włączenie/wyłączenie grupy lub warstwy pokazuje się na raz,
nie kafelkami.

W Krita PS Blend If, Color Lookup i Selective Color działają na żywo, jak w
Photoshopie. W oficjalnej Kricie wtyczka liczy je sama (z odświeżaniem po
zakończeniu pociągnięcia). Dokumenty z warstwami Color Lookup / Selective
Color zrobionymi w Krita PS wymagają Krita PS.

## Jak pobrać i uruchomić

1. Wejdź w **Releases** (prawa kolumna na stronie repozytorium) i wybierz
   najnowszy build.
2. Pobierz plik `Krita-PS-5.3.4.1-buildN.zip` i rozpakuj go w dowolnym
   folderze (np. `C:\Krita-PS`).
3. Uruchom `bin\krita.exe` z rozpakowanego folderu.

To jeden plik: wtyczka `ps_tools` i model AI są w środku i działają od
razu, niczego nie trzeba importować ani włączać.

Oficjalna Krita zostaje nietknięta. Obie wersje korzystają z tych samych
ustawień i zasobów (folder `%APPDATA%\krita`). Jeśli kiedyś zaimportowałeś
`ps_tools` do Krity (dla oficjalnej wersji), Krita PS i tak używa swojej,
dołączonej kopii. `ps_tools_plugin.zip` (na stronie buildu) jest tylko dla
oficjalnej Krity: *Tools → Scripts → Import Python Plugin from File*.

## Co jest w repozytorium

| Folder | Zawartość |
|---|---|
| `plugin/` | wtyczka Pythona `ps_tools` i jej testy |
| `krita/` | pliki dokładane do źródeł Krity (np. `plugins/filters/psfilters`) i łatki silnika (`patches/*.patch`) |
| `ci/` | skrypty budowania (`build_windows.ps1`, `prepare_source.py`) |
| `.github/workflows/` | budowanie dla Windows na serwerach GitHuba i testy |

Budowanie odtwarza oficjalny proces KDE (krita-deps-management,
`run-ci-build.py`, `build-windows-package.py`) z kompilatorem llvm-mingw.

Krita jest na licencji GPL; zmiany w tym repozytorium również.
