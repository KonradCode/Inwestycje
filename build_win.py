from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
VERSION_FILE = ROOT / "VERSION"
VERSION_INFO_FILE = ROOT / "WinInwest_version_info.txt"


def increment_version(version: str) -> str:
    match = re.fullmatch(r"(\d+)\.(\d+)", version)
    if not match:
        raise ValueError(f"Nieprawidłowy format wersji w pliku VERSION: {version!r}")
    major, minor = map(int, match.groups())
    return f"{major}.{minor + 1}"


def make_version_info(version: str) -> str:
    major, minor = map(int, version.split("."))
    version_tuple = f"({major}, {minor}, 0, 0)"
    return f'''VSVersionInfo(
  ffi=FixedFileInfo(
    filevers={version_tuple}, prodvers={version_tuple},
    mask=0x3f, flags=0x0, OS=0x4, fileType=0x1, subtype=0x0,
    date=(0, 0)
  ),
  kids=[
    StringFileInfo([
      StringTable("040904B0", [
        StringStruct("CompanyName", ""),
        StringStruct("FileDescription", "Inwestycje - Stopa zwrotu"),
        StringStruct("FileVersion", "{version}"),
        StringStruct("InternalName", "WinInwest"),
        StringStruct("OriginalFilename", "WinInwest.exe"),
        StringStruct("ProductName", "WinInwest"),
        StringStruct("ProductVersion", "{version}")
      ])
    ]),
    VarFileInfo([VarStruct("Translation", [1033, 1200])])
  ]
)'''


def main() -> None:
    version = VERSION_FILE.read_text(encoding="utf-8").strip()
    VERSION_INFO_FILE.write_text(make_version_info(version), encoding="utf-8")

    command = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        "--onefile",
        "--windowed",
        "--name",
        "WinInwest",
        "--version-file",
        str(VERSION_INFO_FILE),
        "--add-data",
        f"{ROOT / 'podsumowanie_inwestycji_1000_usd.csv'};.",
        "--add-data",
        f"{ROOT / 'wartosc_inwestycji_1000_usd.png'};.",
        "--add-data",
        f"{VERSION_FILE};.",
        str(ROOT / "inwestycje_gui.py"),
    ]
    subprocess.run(command, cwd=ROOT, check=True)

    next_version = increment_version(version)
    VERSION_FILE.write_text(f"{next_version}\n", encoding="utf-8")
    print(f"Zbudowano dist/WinInwest.exe w wersji {version}.")
    print(f"Następna kompilacja otrzyma wersję {next_version}.")


if __name__ == "__main__":
    main()
