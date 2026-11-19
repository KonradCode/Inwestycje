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

    data_files = [
        "fx_m.csv",
        "cpiyus_m_m.csv",
        "11b_m.csv",
        "orcl_us_m.csv",
        "msft_us_m.csv",
        "etfbtbsp_pl_m.csv",
        "ief_us_m1.csv",
        "googl_us_m.csv",
        "meta_us_m.csv",
        "nvda_us_m.csv",
        "avgo_us_m.csv",
        "amzn_us_m.csv",
        "aapl_us_m.csv",
        "tsm_us_m.csv",
        "VERSION",
    ]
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
    ]
    for filename in data_files:
        command.extend(["--add-data", f"{ROOT / filename};."])
    command.append(str(ROOT / "apka_inwest_gui.py"))
    subprocess.run(command, cwd=ROOT, check=True)

    next_version = increment_version(version)
    VERSION_FILE.write_text(f"{next_version}\n", encoding="utf-8")
    print(f"Zbudowano dist/WinInwest.exe w wersji {version}.")
    print(f"Następna kompilacja otrzyma wersję {next_version}.")


if __name__ == "__main__":
    main()
