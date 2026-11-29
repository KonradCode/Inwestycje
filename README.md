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

Skrypty zwiększają wersję w `VERSION` po udanym zbudowaniu odpowiedniego
wydania. Wygenerowane katalogi `build/` i `dist/` nie są śledzone przez Git.
