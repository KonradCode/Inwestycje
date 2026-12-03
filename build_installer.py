from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

from build_apka_inwest import (
    APP_NAME,
    ROOT,
    VERSION_FILE,
    VERSION_INFO_FILE,
    build_env_with_python_dll_dirs,
    increment_version,
    make_version_info,
)

ISS_FILE = ROOT / "installer.iss"
STAGING_ROOT = ROOT / "build" / "installer" / "staging"
PAYLOAD_DIR = STAGING_ROOT / APP_NAME
DATA_DIR = ROOT / "Dane"


def find_inno_compiler() -> Path | None:
    executable = shutil.which("ISCC.exe") or shutil.which("ISCC")
    if executable:
        return Path(executable)

    program_files = [os.environ.get("ProgramFiles(x86)"), os.environ.get("ProgramFiles")]
    candidates = [
        Path(folder) / "Inno Setup 6" / "ISCC.exe"
        for folder in program_files
        if folder
    ]
    local_app_data = os.environ.get("LOCALAPPDATA")
    if local_app_data:
        candidates.append(Path(local_app_data) / "Programs" / "Inno Setup 6" / "ISCC.exe")
    return next((path for path in candidates if path.is_file()), None)


def main() -> None:
    version = VERSION_FILE.read_text(encoding="utf-8").strip()
    VERSION_INFO_FILE.write_text(make_version_info(version), encoding="utf-8")
    instrument_config = json.loads((DATA_DIR / "instrumenty.json").read_text(encoding="utf-8"))
    data_files = [entry["name"] for entry in instrument_config["files"]] + ["instrumenty.json"]

    command = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        "--onedir",
        "--contents-directory",
        "dlls",
        "--windowed",
        "--name",
        APP_NAME,
        "--version-file",
        str(VERSION_INFO_FILE),
        "--distpath",
        str(STAGING_ROOT),
        "--workpath",
        str(ROOT / "build" / "installer" / "work"),
        "--specpath",
        str(ROOT / "build" / "installer" / "spec"),
        str(ROOT / "apka_inwest_gui.py"),
    ]
    subprocess.run(command, cwd=ROOT, env=build_env_with_python_dll_dirs(), check=True)

    packaged_data = PAYLOAD_DIR / "dane"
    packaged_data.mkdir(parents=True, exist_ok=True)
    for filename in data_files:
        source = DATA_DIR / filename
        if not source.is_file():
            raise FileNotFoundError(f"Brak pliku danych aplikacji: {source}")
        shutil.copy2(source, packaged_data / filename)
    shutil.copy2(VERSION_FILE, packaged_data / "VERSION")

    packaged_locales = PAYLOAD_DIR / "locales"
    packaged_locales.mkdir(parents=True, exist_ok=True)
    for locale_path in sorted((ROOT / "locales").glob("*.json")):
        shutil.copy2(locale_path, packaged_locales / locale_path.name)

    compiler = find_inno_compiler()
    if compiler is None:
        print(f"Przygotowano pliki instalacyjne w {PAYLOAD_DIR}.")
        print("Nie znaleziono Inno Setup (ISCC.exe); instalator nie został skompilowany.")
        print("Zainstaluj Inno Setup 6 i uruchom ten skrypt ponownie, aby utworzyć setup.exe.")
        return

    (ROOT / "dist" / "installer").mkdir(parents=True, exist_ok=True)
    environment = os.environ.copy()
    environment["ANALIZATOR_APP_VERSION"] = version
    subprocess.run([str(compiler), str(ISS_FILE)], cwd=ROOT, env=environment, check=True)

    next_version = increment_version(version)
    VERSION_FILE.write_text(f"{next_version}\n", encoding="utf-8")
    print(f"Zbudowano instalator w wersji {version}.")
    print(f"Następna kompilacja otrzyma wersję {next_version}.")


if __name__ == "__main__":
    main()
