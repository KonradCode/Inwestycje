from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path


def build_env_with_python_dll_dirs() -> dict[str, str]:
    """Ensure PyInstaller sees conda/Python runtime DLLs (e.g. OpenSSL in Library/bin)."""
    env = os.environ.copy()
    prefix = Path(sys.prefix).resolve()
    exe_dir = Path(sys.executable).resolve().parent
    candidate_dirs = [
        exe_dir,
        prefix / "Library" / "bin",
        prefix / "Library" / "mingw-w64" / "bin",
        prefix / "Library" / "usr" / "bin",
        prefix / "DLLs",
    ]
    existing_path = env.get("PATH", "").split(os.pathsep) if env.get("PATH") else []
    extra_dirs = [str(p) for p in candidate_dirs if p.is_dir()]
    merged = list(dict.fromkeys([*extra_dirs, *existing_path]))
    env["PATH"] = os.pathsep.join(merged)
    return env

ROOT = Path(__file__).resolve().parent
VERSION_FILE = ROOT / "VERSION"
APP_NAME = "AnalizatorInwestycyjny"
APP_DISPLAY_NAME = "Analizator inwestycyjny"
VERSION_INFO_FILE = ROOT / f"{APP_NAME}_version_info.txt"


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
        StringStruct("FileDescription", "{APP_DISPLAY_NAME}"),
        StringStruct("FileVersion", "{version}"),
        StringStruct("InternalName", "{APP_NAME}"),
        StringStruct("OriginalFilename", "{APP_NAME}.exe"),
        StringStruct("ProductName", "{APP_DISPLAY_NAME}"),
        StringStruct("ProductVersion", "{version}")
      ])
    ]),
    VarFileInfo([VarStruct("Translation", [1033, 1200])])
  ]
)'''


def main() -> None:
    version = VERSION_FILE.read_text(encoding="utf-8").strip()
    VERSION_INFO_FILE.write_text(make_version_info(version), encoding="utf-8")

    instrument_config = json.loads((ROOT / "Dane" / "instrumenty.json").read_text(encoding="utf-8"))
    data_files = [entry["name"] for entry in instrument_config["files"]] + ["instrumenty.json"]
    # To build both variants again, switch to:
    # build_modes = ("--onefile", "--onedir")
    build_modes = ("--onefile",)
    for build_mode in build_modes:
        mode_name = build_mode.removeprefix("--")
        mode_dir = ROOT / "build" / mode_name
        work_dir = mode_dir / "work"
        spec_dir = mode_dir / "spec"
        work_dir.mkdir(parents=True, exist_ok=True)
        spec_dir.mkdir(parents=True, exist_ok=True)

        command = [
            sys.executable,
            "-m",
            "PyInstaller",
            "--noconfirm",
            "--clean",
            build_mode,
            "--windowed",
            "--name",
            APP_NAME,
            "--version-file",
            str(VERSION_INFO_FILE),
            "--distpath",
            str(ROOT / "dist"),
            "--workpath",
            str(work_dir),
            "--specpath",
            str(spec_dir),
        ]
        for filename in data_files:
            data_path = ROOT / "Dane" / filename
            if not data_path.is_file():
                raise FileNotFoundError(f"Brak pliku danych aplikacji: {data_path}")
            command.extend(["--add-data", f"{data_path};dane"])
        for locale_path in sorted((ROOT / "locales").glob("*.json")):
            command.extend(["--add-data", f"{locale_path};locales"])
        command.extend(["--add-data", f"{VERSION_FILE};dane"])
        command.append(str(ROOT / "apka_inwest_gui.py"))
        subprocess.run(command, cwd=ROOT, env=build_env_with_python_dll_dirs(), check=True)

    next_version = increment_version(version)
    VERSION_FILE.write_text(f"{next_version}\n", encoding="utf-8")
    print(f"Zbudowano dist/{APP_NAME}.exe w wersji {version}.")
    print(f"Następna kompilacja otrzyma wersję {next_version}.")


if __name__ == "__main__":
    main()
