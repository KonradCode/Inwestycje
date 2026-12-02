# Analizator inwestycyjny

## Układ danych

Aplikacja ładuje szeregi CSV z katalogu `dane` obok programu. W repozytorium
pliki źródłowe używane do budowania znajdują się w `Dane/`; oryginalne pliki
CSV w katalogu głównym pozostają na miejscu dla starszych skryptów i notebooków.

Instalacja ma strukturę:

```text
AnalizatorInwestycyjny.exe
├── dlls/       # biblioteki i pliki runtime PyInstaller
└── dane/       # CSV oraz plik VERSION
```

## Budowanie

Wymagany jest 64-bitowy Python z zależnościami aplikacji i PyInstaller.

- `python build_apka_inwest.py` buduje jednoplikowy EXE w `dist/`.
- `python build_installer.py` przygotowuje pakiet katalogowy w
  `build/installer/staging/AnalizatorInwestycyjny/` i, gdy dostępny jest
  kompilator Inno Setup 6 (`ISCC.exe`), tworzy instalator w `dist/installer/`.

Instalator kopiuje aplikację, biblioteki i pliki CSV do Program Files, tworzy
skrót w menu Start oraz opcjonalny skrót na pulpicie. Inno Setup 6 można pobrać
z oficjalnej strony: https://jrsoftware.org/isinfo.php.

## Katalog instrumentów i aktualizacje danych

`Dane/instrumenty.json` jest lokalnym źródłem listy instrumentów i zapisuje też
`comparison_assets`, czyli aktywa aktualnie wybrane do analizy. Aplikacja nie
pobiera katalogu automatycznie. Przy uruchomieniu sprawdza jedynie dostępność
repozytorium; połączenie sygnalizuje kropka na pasku stanu. Polecenie
`Dane > Sprawdź aktualizacje instrumentów` jest dostępne tylko przy połączeniu.

Ręczne sprawdzenie porównuje lokalny katalog z
`KonradCode/Data/Inwestycje/instrumenty.json`. Nowe instrumenty i nowsze CSV
są wyświetlane użytkownikowi, a dodanie lub pobranie wymaga potwierdzenia.
Zdalny plik powinien zawierać listy `assets` i `files`; każdy rekord pliku ma
`name` oraz Git blob SHA-1 w `git_blob_sha1`. Przyjęte instrumenty i pliki są
zapisywane lokalnie. W instalacji katalog zapisywalny znajduje się w
`%LOCALAPPDATA%/AnalizatorInwestycyjny/dane`; przy uruchomieniu ze źródeł jest

to `Dane/`.

Skrypty zwiększają wersję w `VERSION` po udanym zbudowaniu odpowiedniego
wydania. Wygenerowane katalogi `build/` i `dist/` nie są śledzone przez Git.


## Wygląd Programu - zakładka Instrumenty (USD)
![Instrumenty (USD)](docs/images/instrumenty_usd.png)

## Wygląd Programu - zakładka Instrumenty (PLN)
![Instrumenty (PLN)](docs/images/instrumenty_pln.png)

## Wygląd Programu - zakładka Instrumenty (EUR)
![Instrumenty (EUR)](docs/images/instrumenty_eur.png)

## Wygląd Programu - zakładka Wykres
![Wykres](docs/images/wykres.png)
