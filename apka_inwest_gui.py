from __future__ import annotations

import csv
import hashlib
import json
import os
import queue
import re
import shutil
import sys
import tempfile
import threading
import tkinter as tk
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

import pandas as pd
from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg
from matplotlib.figure import Figure
from matplotlib.ticker import StrMethodFormatter

APP_DIR = Path(__file__).resolve().parent
BUNDLE_DIR = Path(getattr(sys, "_MEIPASS", APP_DIR))
EXECUTABLE_DIR = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else APP_DIR
RESOURCE_CANDIDATES = (
    EXECUTABLE_DIR / "dane",
    EXECUTABLE_DIR / "Dane",
    BUNDLE_DIR / "dane",
    BUNDLE_DIR / "Dane",
    APP_DIR / "Dane",
    APP_DIR / "dane",
    BUNDLE_DIR,
    APP_DIR,
)
RESOURCE_DIR = next(
    (directory for directory in RESOURCE_CANDIDATES if (directory / "fx_m.csv").is_file()),
    APP_DIR,
)
APP_NAME = "AnalizatorInwestycyjny"
LOCAL_DATA_DIR = Path(
    os.environ.get("LOCALAPPDATA", Path.home() / ".local" / "share")
) / APP_NAME / "dane"
REMOTE_RAW_BASE = "https://raw.githubusercontent.com/KonradCode/Data/main/Inwestycje"
REMOTE_MANIFEST_URL = f"{REMOTE_RAW_BASE}/instrumenty.json"
REMOTE_PROBE_URL = f"{REMOTE_RAW_BASE}/fx_m.csv"
REMOTE_CONTENTS_API = "https://api.github.com/repos/KonradCode/Data/contents/Inwestycje"
NON_INSTRUMENT_PREFIXES = ("fx_", "cpi", "pkb_", "10y", "podsumowanie_", "apka_inwest_")
KNOWN_INSTRUMENT_METADATA = {
    "ale_m.csv": ("ale", "Allegro (ALE)", "Akcje", "PLN"),
    "cdr_m.csv": ("cdr", "CD Projekt (CDR)", "Akcje", "PLN"),
    "cln_m.csv": ("cln", "Celon Pharma (CLN)", "Akcje", "PLN"),
    "etfbcash_pl_m.csv": ("etfbcash", "PLN Cash (ETF B-Cash*)", "ETF", "PLN"),
    "gpw_m.csv": ("gpw", "GPW", "Akcje", "PLN"),
    "ing_m.csv": ("ing", "ING Bank Śląski (ING)", "Akcje", "PLN"),
    "jsw_m.csv": ("jsw", "JSW", "Akcje", "PLN"),
    "kgh_m.csv": ("kgh", "KGHM", "Akcje", "PLN"),
    "lpp_m.csv": ("lpp", "LPP", "Akcje", "PLN"),
    "mbk_m.csv": ("mbk", "mBank (MBK)", "Akcje", "PLN"),
    "mwig40_m.csv": ("mwig40", "mWIG40", "Indeksy", "PLN"),
    "pco_m.csv": ("pco", "Pepco (PCO)", "Akcje", "PLN"),
    "peo_m.csv": ("peo", "Bank Pekao (PEO)", "Akcje", "PLN"),
    "pkn_m.csv": ("pkn", "ORLEN (PKN)", "Akcje", "PLN"),
    "pko_m.csv": ("pko", "PKO BP (PKO)", "Akcje", "PLN"),
    "pzu_m.csv": ("pzu", "PZU", "Akcje", "PLN"),
    "swig80tr_m.csv": ("swig80tr", "sWIG80TR", "Indeksy", "PLN"),
    "tpe_m.csv": ("tpe", "Tauron (TPE)", "Akcje", "PLN"),
    "wig_m.csv": ("wig", "WIG", "Indeksy", "PLN"),
    "wig20_m.csv": ("wig20", "WIG20", "Indeksy", "PLN"),
}
VERSION_CANDIDATES = (RESOURCE_DIR / "VERSION", BUNDLE_DIR / "VERSION", APP_DIR / "VERSION")
VERSION_FILE = next((path for path in VERSION_CANDIDATES if path.is_file()), VERSION_CANDIDATES[0])
APP_VERSION = VERSION_FILE.read_text(encoding="utf-8").strip() if VERSION_FILE.exists() else "0.1"
INITIAL_USD = 1000.0


def save_json_atomic(path: Path, payload: dict) -> None:
    temporary_path = path.with_suffix(".json.tmp")
    temporary_path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    temporary_path.replace(path)


def _csv_max_date(path: Path) -> pd.Timestamp | None:
    try:
        dates = pd.read_csv(path, usecols=["Data"], comment="#", parse_dates=["Data"])["Data"].dropna()
        return None if dates.empty else pd.Timestamp(dates.max())
    except Exception:
        return None


def initialize_writable_data_dir(
    resource_dir: Path | None = None,
    local_dir: Path | None = None,
    app_version: str = APP_VERSION,
    is_frozen: bool | None = None,
) -> Path:
    source_dir = RESOURCE_DIR if resource_dir is None else resource_dir
    target_dir = LOCAL_DATA_DIR if local_dir is None else local_dir
    frozen = getattr(sys, "frozen", False) if is_frozen is None else is_frozen
    if not frozen:
        return source_dir

    target_manifest = target_dir / "instrumenty.json"
    marker_file = target_dir / ".bundled_version"
    if not target_manifest.is_file():
        target_dir.mkdir(parents=True, exist_ok=True)
        for source in source_dir.iterdir():
            if source.is_file() and source.suffix.lower() in {".csv", ".json"}:
                shutil.copy2(source, target_dir / source.name)
        marker_file.write_text(app_version + "\n", encoding="utf-8")
        return target_dir

    stored_version = marker_file.read_text(encoding="utf-8").strip() if marker_file.is_file() else ""
    source_manifest = source_dir / "instrumenty.json"
    if stored_version != app_version and source_manifest.is_file():
        bundled_config = load_instrument_config(source_dir)
        try:
            local_config = load_instrument_config(target_dir)
        except Exception:
            local_config = {"schema_version": 1, "files": [], "assets": []}

        local_assets = {asset["id"]: asset for asset in local_config.get("assets", [])}
        for asset in bundled_config.get("assets", []):
            local_assets.setdefault(asset["id"], asset)
        local_config["assets"] = list(local_assets.values())

        local_files = {entry["name"]: entry for entry in local_config.get("files", [])}
        for entry in bundled_config.get("files", []):
            filename = entry["name"]
            src_file = source_dir / filename
            dst_file = target_dir / filename
            if not src_file.is_file():
                continue
            should_copy = not dst_file.is_file()
            if not should_copy and local_files.get(filename, {}).get("git_blob_sha1") != entry["git_blob_sha1"]:
                src_max = _csv_max_date(src_file)
                dst_max = _csv_max_date(dst_file)
                should_copy = dst_max is None or (src_max is not None and src_max >= dst_max)
            if should_copy:
                shutil.copy2(src_file, dst_file)
                local_files[filename] = entry

        local_config["files"] = list(local_files.values())
        save_json_atomic(target_manifest, local_config)
        marker_file.write_text(app_version + "\n", encoding="utf-8")

    return target_dir


def validate_instrument_config(config: dict) -> None:
    if not isinstance(config, dict) or config.get("schema_version") != 1:
        raise ValueError("Nieobsługiwana wersja formatu instrumenty.json.")
    assets = config.get("assets")
    files = config.get("files", [])
    if not isinstance(assets, list) or not isinstance(files, list):
        raise ValueError("Plik instrumenty.json musi zawierać listy assets i files.")

    file_names = set()
    for entry in files:
        filename = entry.get("name", "")
        digest = entry.get("git_blob_sha1", "")
        if Path(filename).name != filename or not filename.lower().endswith(".csv"):
            raise ValueError(f"Nieprawidłowa nazwa pliku w instrumenty.json: {filename!r}")
        if len(digest) != 40 or any(char not in "0123456789abcdef" for char in digest.lower()):
            raise ValueError(f"Nieprawidłowa suma Git blob SHA-1 dla {filename}.")
        if filename in file_names:
            raise ValueError(f"Powtórzony plik w instrumenty.json: {filename}")
        file_names.add(filename)

    asset_ids, asset_names = set(), set()
    valid_calculations = {"price", "eur", "cash_usd", "cash_pln"}
    for asset in assets:
        if not isinstance(asset, dict):
            raise ValueError("Każdy instrument musi być obiektem JSON.")
        asset_id, name, calculation = asset.get("id"), asset.get("name"), asset.get("calculation")
        if not asset_id or not name or calculation not in valid_calculations:
            raise ValueError(f"Nieprawidłowa definicja instrumentu: {asset!r}")
        if asset_id in asset_ids or name in asset_names:
            raise ValueError(f"Powtórzony identyfikator lub nazwa instrumentu: {name}")
        asset_ids.add(asset_id)
        asset_names.add(name)
        if calculation == "price":
            filename = asset.get("file", "")
            if filename not in file_names or asset.get("currency") not in {"USD", "PLN"}:
                raise ValueError(f"Instrument {name} ma nieprawidłowy plik lub walutę.")


def load_instrument_config(directory: Path) -> dict:
    config_path = directory / "instrumenty.json"
    config = json.loads(config_path.read_text(encoding="utf-8"))
    validate_instrument_config(config)
    return config


def git_blob_sha1(content: bytes) -> str:
    header = b"blob " + str(len(content)).encode("ascii") + b"\0"
    return hashlib.sha1(header + content).hexdigest()


def request_bytes(
    url: str,
    timeout: float = 10.0,
    method: str = "GET",
    headers: dict[str, str] | None = None,
) -> bytes:
    request_headers = {"User-Agent": "AnalizatorInwestycyjny"}
    if headers:
        request_headers.update(headers)
    request = urllib.request.Request(url, method=method, headers=request_headers)
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return response.read() if method != "HEAD" else b""


def is_price_instrument_header(header_line: str) -> bool:
    columns = {col.strip().lstrip("\ufeff") for col in header_line.split(",")}
    return {"Data", "Zamkniecie", "Wolumen"}.issubset(columns)


def _first_csv_header_from_bytes(raw_bytes: bytes) -> str:
    text = raw_bytes.decode("utf-8-sig", errors="replace")
    for line in text.splitlines():
        stripped = line.strip()
        if stripped and not stripped.startswith("#"):
            return stripped
    return ""


def infer_asset_from_filename(
    filename: str,
    existing_ids: set[str],
    existing_names: set[str],
) -> dict:
    lower_name = filename.lower()
    if lower_name in KNOWN_INSTRUMENT_METADATA:
        base_id, base_name, asset_type, currency = KNOWN_INSTRUMENT_METADATA[lower_name]
    else:
        stem = Path(filename).stem
        cleaned = re.sub(r"(_us|_pl)?_m\d*$", "", stem, flags=re.IGNORECASE)
        cleaned = re.sub(r"[^a-zA-Z0-9_-]+", "_", cleaned).strip("_") or stem
        base_id = cleaned.lower()
        currency = "USD" if re.search(r"_us(_|\.|$)", lower_name) else "PLN"
        if any(token in base_id for token in ("wig", "sp500", "ndq", "dax")):
            asset_type = "Indeksy"
        elif "etf" in base_id:
            asset_type = "ETF"
        else:
            asset_type = "Akcje"
        base_name = cleaned.upper() if len(cleaned) <= 6 else cleaned.replace("_", " ").title()

    asset_id = base_id
    suffix = 2
    while asset_id in existing_ids:
        asset_id = f"{base_id}_{suffix}"
        suffix += 1

    name = base_name
    suffix = 2
    while name in existing_names:
        name = f"{base_name} ({suffix})"
        suffix += 1

    return {
        "id": asset_id,
        "name": name,
        "type": asset_type,
        "calculation": "price",
        "file": filename,
        "currency": currency,
    }


def discover_local_instruments(directory: Path, config: dict) -> list[dict]:
    if not directory.is_dir():
        return []
    known_files = {entry["name"] for entry in config.get("files", [])}
    asset_files = {asset.get("file") for asset in config.get("assets", []) if asset.get("file")}
    existing_ids = {asset["id"] for asset in config.get("assets", [])}
    existing_names = {asset["name"] for asset in config.get("assets", [])}
    added_assets: list[dict] = []

    for csv_path in sorted(directory.glob("*.csv")):
        filename = csv_path.name
        if filename.lower().startswith(NON_INSTRUMENT_PREFIXES):
            continue
        if filename in known_files or filename in asset_files:
            continue
        try:
            with csv_path.open("r", encoding="utf-8-sig", errors="replace") as handle:
                header_line = ""
                for line in handle:
                    stripped = line.strip()
                    if stripped and not stripped.startswith("#"):
                        header_line = stripped
                        break
            if not is_price_instrument_header(header_line):
                continue
            digest = git_blob_sha1(csv_path.read_bytes())
        except Exception:
            continue

        asset = infer_asset_from_filename(filename, existing_ids, existing_names)
        existing_ids.add(asset["id"])
        existing_names.add(asset["name"])
        config.setdefault("files", []).append({"name": filename, "git_blob_sha1": digest})
        config.setdefault("assets", []).append(asset)
        known_files.add(filename)
        asset_files.add(filename)
        added_assets.append(asset)

    return added_assets


def discover_remote_csv_instruments(
    manifest: dict,
    fetcher=request_bytes,
) -> tuple[list[dict], list[dict]]:
    try:
        listing_bytes = fetcher(REMOTE_CONTENTS_API, timeout=8.0)
        items = json.loads(listing_bytes.decode("utf-8"))
    except Exception:
        return [], []
    if not isinstance(items, list):
        return [], []

    manifest_files = {entry["name"] for entry in manifest.get("files", [])}
    manifest_asset_files = {asset.get("file") for asset in manifest.get("assets", []) if asset.get("file")}
    candidates = [
        item for item in items
        if isinstance(item, dict)
        and item.get("type") == "file"
        and str(item.get("name", "")).lower().endswith(".csv")
        and item["name"] not in manifest_files
        and item["name"] not in manifest_asset_files
        and not item["name"].lower().startswith(NON_INSTRUMENT_PREFIXES)
        and len(str(item.get("sha", ""))) == 40
    ]
    if not candidates:
        return [], []

    def probe_candidate(item: dict) -> dict | None:
        filename = item["name"]
        try:
            head_bytes = fetcher(
                f"{REMOTE_RAW_BASE}/{filename}",
                timeout=6.0,
                headers={"Range": "bytes=0-511"},
            )
            if is_price_instrument_header(_first_csv_header_from_bytes(head_bytes)):
                return item
        except Exception:
            return None
        return None

    with ThreadPoolExecutor(max_workers=6) as executor:
        verified_items = [item for item in executor.map(probe_candidate, candidates) if item is not None]

    existing_ids = {asset["id"] for asset in manifest.get("assets", [])}
    existing_names = {asset["name"] for asset in manifest.get("assets", [])}
    discovered_assets: list[dict] = []
    discovered_files: list[dict] = []
    for item in sorted(verified_items, key=lambda entry: entry["name"].lower()):
        filename = item["name"]
        asset = infer_asset_from_filename(filename, existing_ids, existing_names)
        existing_ids.add(asset["id"])
        existing_names.add(asset["name"])
        discovered_assets.append(asset)
        discovered_files.append({"name": filename, "git_blob_sha1": item["sha"]})

    return discovered_assets, discovered_files


def monthly_close(filename: str) -> pd.Series:
    frame = pd.read_csv(RESOURCE_DIR / filename, comment="#", parse_dates=["Data"])
    series = pd.to_numeric(frame.set_index("Data")["Zamkniecie"], errors="coerce").dropna()
    series = series[~series.index.duplicated(keep="last")].sort_index()
    series.index = series.index.to_period("M").to_timestamp("M")
    return series.groupby(level=0).last()


def load_monthly_csv(filename: str, columns: list[str]) -> pd.DataFrame:
    frame = pd.read_csv(RESOURCE_DIR / filename, comment="#", parse_dates=["Data"])
    frame = frame.set_index("Data").sort_index()
    frame = frame[columns].apply(pd.to_numeric, errors="coerce")
    frame.index = frame.index.to_period("M").to_timestamp("M")
    return frame.groupby(level=0).last().dropna(how="all")


def excel_column_name(number: int) -> str:
    result = ""
    while number:
        number, remainder = divmod(number - 1, 26)
        result = chr(65 + remainder) + result
    return result


CURRENCY_TABS = ("USD", "PLN", "EUR")
TABLE_COLUMNS = ("plot", "asset", "start", "start_ref", "end_date", "end_main", "end_secondary", "real_usd", "return")
TABLE_COLUMN_CONFIG = {
    "USD": {
        "tab_title": "Instrumenty (USD)",
        "sheet_name": "Instrumenty USD",
        "headers": {
            "plot": "Wykres",
            "asset": "Instrument",
            "start": "Początek",
            "start_ref": "Start (PLN)",
            "end_date": "Koniec",
            "end_main": "Koniec (USD)",
            "end_secondary": "Koniec (PLN)",
            "real_usd": "USD realnie*",
            "return": "Zwrot (USD)",
        },
    },
    "PLN": {
        "tab_title": "Instrumenty (PLN)",
        "sheet_name": "Instrumenty PLN",
        "headers": {
            "plot": "Wykres",
            "asset": "Instrument",
            "start": "Początek",
            "start_ref": "Start (PLN)",
            "end_date": "Koniec",
            "end_main": "Koniec (PLN)",
            "end_secondary": "Koniec (USD)",
            "real_usd": "USD realnie*",
            "return": "Zwrot (PLN)",
        },
    },
    "EUR": {
        "tab_title": "Instrumenty (EUR)",
        "sheet_name": "Instrumenty EUR",
        "headers": {
            "plot": "Wykres",
            "asset": "Instrument",
            "start": "Początek",
            "start_ref": "Start (EUR)",
            "end_date": "Koniec",
            "end_main": "Koniec (EUR)",
            "end_secondary": "Koniec (PLN)",
            "real_usd": "USD realnie*",
            "return": "Zwrot (EUR)",
        },
    },
}


def asof_float(series: pd.Series, target: pd.Timestamp) -> float | None:
    if series.empty:
        return None
    value = series.asof(target)
    return None if pd.isna(value) else float(value)


def align_rates(rate_series: pd.Series, target_index: pd.Index) -> pd.Series:
    if rate_series.empty or target_index.empty:
        return pd.Series(dtype=float, index=target_index)
    return rate_series.reindex(rate_series.index.union(target_index)).sort_index().ffill().reindex(target_index)


def convert_amount(
    amount: float,
    from_currency: str,
    to_currency: str,
    usd_pln: float,
    eur_pln: float,
) -> float:
    if from_currency == to_currency:
        return amount
    if from_currency == "USD":
        pln = amount * usd_pln
    elif from_currency == "EUR":
        pln = amount * eur_pln
    else:
        pln = amount
    if to_currency == "PLN":
        return pln
    if to_currency == "USD":
        return pln / usd_pln
    return pln / eur_pln


def convert_series_currency(series_usd: pd.Series, fx: pd.DataFrame, target_currency: str) -> pd.Series:
    if series_usd.empty or target_currency == "USD":
        return series_usd
    usd_pln = align_rates(fx["USD"], series_usd.index)
    if target_currency == "PLN":
        return (series_usd * usd_pln).rename(series_usd.name)
    eur_pln = align_rates(fx["EUR"], series_usd.index)
    return (series_usd * usd_pln / eur_pln).rename(series_usd.name)


def compute_asset_series(
    name: str,
    asset: dict,
    close_series: pd.Series | None,
    fx: pd.DataFrame,
    start: pd.Timestamp,
    end: pd.Timestamp,
    amount: float,
    currency: str,
) -> pd.Series:
    if fx.empty:
        return pd.Series(dtype=float, name=name)
    start = max(start, fx.index.min())
    usd_rate = fx["USD"]
    eur_rate = fx["EUR"]
    period_fx = fx.loc[(fx.index >= start) & (fx.index <= end)]

    calculation = asset.get("calculation")
    if calculation == "cash_usd":
        if period_fx.empty:
            return pd.Series(dtype=float, name=name)
        initial_usd = convert_amount(
            amount, currency, "USD", float(period_fx["USD"].iloc[0]), float(period_fx["EUR"].iloc[0])
        )
        return pd.Series(initial_usd, index=period_fx.index, name=name)

    if calculation == "cash_pln":
        period_fx = period_fx.dropna(subset=["USD"])
        if period_fx.empty:
            return pd.Series(dtype=float, name=name)
        initial_pln = convert_amount(
            amount, currency, "PLN", float(period_fx["USD"].iloc[0]), float(period_fx["EUR"].iloc[0])
        )
        return (initial_pln / period_fx["USD"]).rename(name)

    if calculation == "eur":
        period_fx = period_fx.dropna(subset=["EUR", "USD"])
        if period_fx.empty:
            return pd.Series(dtype=float, name=name)
        initial_usd = convert_amount(
            amount, currency, "USD", float(period_fx["USD"].iloc[0]), float(period_fx["EUR"].iloc[0])
        )
        usd_per_eur = period_fx["EUR"] / period_fx["USD"]
        return (initial_usd * usd_per_eur / usd_per_eur.iloc[0]).rename(name)

    if close_series is None:
        return pd.Series(dtype=float, name=name)
    close = close_series.loc[(close_series.index >= start) & (close_series.index <= end)]
    if close.empty:
        return pd.Series(dtype=float, name=name)

    if asset.get("currency") == "USD":
        start_usd_pln = asof_float(usd_rate, close.index[0])
        start_eur_pln = asof_float(eur_rate, close.index[0])
        if start_usd_pln is None or start_eur_pln is None:
            return pd.Series(dtype=float, name=name)
        initial_usd = convert_amount(amount, currency, "USD", start_usd_pln, start_eur_pln)
        return (initial_usd * close / close.iloc[0]).rename(name)

    usd_rates = align_rates(usd_rate, close.index)
    eur_rates = align_rates(eur_rate, close.index)
    valid = close.notna() & usd_rates.notna() & eur_rates.notna()
    close = close.loc[valid]
    usd_rates = usd_rates.loc[valid]
    eur_rates = eur_rates.loc[valid]
    if close.empty:
        return pd.Series(dtype=float, name=name)
    initial_pln = convert_amount(
        amount, currency, "PLN", float(usd_rates.iloc[0]), float(eur_rates.iloc[0])
    )
    return (initial_pln * close / close.iloc[0] / usd_rates).rename(name)


def summarize_asset(
    name: str,
    series: pd.Series,
    fx: pd.DataFrame,
    cpi_index: pd.Series,
    amount: float,
    input_currency: str,
    target_currency: str = "USD",
) -> tuple | None:
    if series.empty:
        return None
    first_date, last_date = series.index[0], series.index[-1]
    start_usd_pln = asof_float(fx["USD"], first_date)
    start_eur_pln = asof_float(fx["EUR"], first_date)
    end_usd_pln = asof_float(fx["USD"], last_date)
    end_eur_pln = asof_float(fx["EUR"], last_date)
    if None in (start_usd_pln, start_eur_pln, end_usd_pln, end_eur_pln):
        return None

    start_vals = {
        curr: convert_amount(amount, input_currency, curr, start_usd_pln, start_eur_pln)
        for curr in CURRENCY_TABS
    }
    final_usd = float(series.iloc[-1])
    final_pln = final_usd * end_usd_pln
    final_eur = final_pln / end_eur_pln
    end_vals = {"USD": final_usd, "PLN": final_pln, "EUR": final_eur}

    cpi_start = asof_float(cpi_index, first_date)
    cpi_end = asof_float(cpi_index, last_date)
    if cpi_start is None or cpi_end is None or cpi_start == 0:
        real_final_usd = float("nan")
    else:
        real_final_usd = final_usd / (cpi_end / cpi_start)

    return_pct = (end_vals[target_currency] / start_vals[target_currency] - 1) * 100
    if target_currency == "USD":
        start_ref, end_main, end_secondary = start_vals["PLN"], end_vals["USD"], end_vals["PLN"]
    elif target_currency == "PLN":
        start_ref, end_main, end_secondary = start_vals["PLN"], end_vals["PLN"], end_vals["USD"]
    else:
        start_ref, end_main, end_secondary = start_vals["EUR"], end_vals["EUR"], end_vals["PLN"]

    return (name, first_date, last_date, start_ref, end_main, end_secondary, real_final_usd, return_pct)


class InvestmentApp(tk.Tk):
    def __init__(self) -> None:
        super().__init__()
        global RESOURCE_DIR
        RESOURCE_DIR = initialize_writable_data_dir()
        self.instrument_config = load_instrument_config(RESOURCE_DIR)
        if discover_local_instruments(RESOURCE_DIR, self.instrument_config):
            validate_instrument_config(self.instrument_config)
            save_json_atomic(RESOURCE_DIR / "instrumenty.json", self.instrument_config)
        self.assets_by_name = {asset["name"]: asset for asset in self.instrument_config["assets"]}
        self.title(f"Analizator inwestycyjny {APP_VERSION}")
        self.geometry("1550x920")
        self.minsize(1050, 700)
        self.configure(bg="#f3f5f8")

        self.fx = load_monthly_csv("fx_m.csv", ["EUR", "USD"])
        self.fx = self.fx.dropna(subset=["EUR", "USD"])
        cpi_frame = load_monthly_csv("cpiyus_m_m.csv", ["Zamkniecie"])
        cpi = cpi_frame["Zamkniecie"].dropna()
        cpi = cpi[cpi > -100]
        self.cpi_index = ((1 + cpi / 100) ** (1 / 12)).cumprod()
        self.closes = {
            name: monthly_close(asset["file"])
            for name, asset in self.assets_by_name.items()
            if asset.get("calculation") == "price"
        }

        self.default_start = pd.Timestamp("2005-02-28")
        self.default_end = self.fx.index.max()
        self.value_series: dict[str, pd.Series] = {}
        self.asset_vars: dict[str, bool] = {}
        self.asset_options = list(self.assets_by_name)
        self.comparison_assets = [
            name for name in self.instrument_config.get("comparison_assets", self.asset_options)
            if name in self.assets_by_name
        ]
        self._sort_reverse: dict[tuple[str, str], bool] = {}
        self._active_cell: tuple[str, str, str] | None = None
        self.tables: dict[str, ttk.Treeview] = {}
        self.table_headers: dict[str, dict[str, str]] = {}
        self.network_results: queue.Queue = queue.Queue()
        self.remote_available = False
        self._build_menu()
        self._build_ui()
        self._update_analysis(show_errors=False)
        self.after(100, self._poll_network_results)
        self._start_connectivity_probe()

    def _build_menu(self) -> None:
        menu_bar = tk.Menu(self)
        file_menu = tk.Menu(menu_bar, tearoff=False)
        export_menu = tk.Menu(file_menu, tearoff=False)
        export_menu.add_command(label="Instrumenty do Excela (.xlsx)", command=self._export_table_excel)
        export_menu.add_command(label="Wykres do JPG", command=self._export_chart_jpg)
        file_menu.add_cascade(label="Eksportuj", menu=export_menu)
        file_menu.add_separator()
        file_menu.add_command(label="Zakończ", command=self.destroy, accelerator="Alt+F4")
        menu_bar.add_cascade(label="Plik", menu=file_menu)
        self.data_menu = tk.Menu(menu_bar, tearoff=False)
        self.data_menu.add_command(
            label="Sprawdź aktualizacje instrumentów",
            command=self._check_remote_updates,
            state="disabled",
        )
        self.data_menu.add_command(
            label="Skanuj lokalne pliki CSV",
            command=self._scan_local_instruments,
        )
        menu_bar.add_cascade(label="Dane", menu=self.data_menu)
        self.config(menu=menu_bar)
        self.bind("<Escape>", lambda _event: self.destroy())

    def _scan_local_instruments(self) -> None:
        added = discover_local_instruments(RESOURCE_DIR, self.instrument_config)
        if not added:
            messagebox.showinfo(
                "Brak nowych plików",
                f"Nie znaleziono nowych plików CSV z instrumentami w:\n{RESOURCE_DIR}",
                parent=self,
            )
            return
        validate_instrument_config(self.instrument_config)
        self.assets_by_name = {asset["name"]: asset for asset in self.instrument_config["assets"]}
        for asset in added:
            self.closes[asset["name"]] = monthly_close(asset["file"])
        self.asset_options = list(self.assets_by_name)
        self.asset_choice.configure(values=self.asset_options)
        self._save_instrument_config()
        self.status_var.set(f"Wykryto lokalnie nowe instrumenty: {len(added)}.")
        names = "\n".join(f"• {asset['name']} ({asset['file']})" for asset in added[:15])
        if len(added) > 15:
            names += f"\n… oraz {len(added) - 15} więcej"
        messagebox.showinfo(
            "Dodano lokalne instrumenty",
            f"Nowe instrumenty są już dostępne na liście wyboru Aktywo:\n\n{names}",
            parent=self,
        )

    def _set_remote_status(self, available: bool, text: str) -> None:
        self.remote_available = available
        color = "#2e9d54" if available else "#9299a3"
        self.connection_dot.itemconfigure(
            self.connection_indicator, fill=color, outline=color
        )
        self.connection_text.set(text)
        state = "normal" if available and not getattr(self, "checking_remote_manifest", False) else "disabled"
        self.data_menu.entryconfigure(0, state=state)

    def _start_connectivity_probe(self) -> None:
        self.connection_text.set("Sprawdzanie połączenia z repozytorium…")
        threading.Thread(target=self._probe_remote_connection, daemon=True).start()

    def _probe_remote_connection(self) -> None:
        try:
            request_bytes(REMOTE_PROBE_URL, timeout=6.0, method="HEAD")
            self.network_results.put(("connection", True, "Repozytorium danych dostępne"))
        except Exception:
            self.network_results.put(("connection", False, "Brak dostępu do repozytorium danych"))

    def _check_remote_updates(self) -> None:
        if not self.remote_available:
            return
        self.checking_remote_manifest = True
        self.data_menu.entryconfigure(0, state="disabled")
        self.connection_text.set("Sprawdzanie zdalnego katalogu instrumentów…")
        threading.Thread(target=self._fetch_remote_manifest, daemon=True).start()

    def _fetch_remote_manifest(self) -> None:
        try:
            content = request_bytes(REMOTE_MANIFEST_URL)
            manifest = json.loads(content.decode("utf-8"))
            validate_instrument_config(manifest)
            extra_assets, extra_files = discover_remote_csv_instruments(manifest)
            if extra_files:
                manifest.setdefault("files", []).extend(extra_files)
                manifest.setdefault("assets", []).extend(extra_assets)
                validate_instrument_config(manifest)

            local_manifest = load_instrument_config(RESOURCE_DIR)
            local_ids = {asset["id"] for asset in local_manifest["assets"]}
            local_asset_files = {
                asset.get("file") for asset in local_manifest["assets"] if asset.get("file")
            }
            remote_assets = manifest["assets"]
            new_assets = [
                asset for asset in remote_assets
                if asset["id"] not in local_ids
                and (not asset.get("file") or asset["file"] not in local_asset_files)
            ]
            remote_files = {entry["name"]: entry for entry in manifest.get("files", [])}
            changed_files = []
            for filename, entry in remote_files.items():
                local_path = RESOURCE_DIR / filename
                local_hash = git_blob_sha1(local_path.read_bytes()) if local_path.is_file() else None
                if local_hash != entry["git_blob_sha1"]:
                    changed_files.append(entry)
            self.network_results.put(("manifest", manifest, new_assets, changed_files, None))
        except Exception as error:
            self.network_results.put(("manifest", None, [], [], str(error)))

    def _poll_network_results(self) -> None:
        try:
            while True:
                result = self.network_results.get_nowait()
                if result[0] == "connection":
                    self._set_remote_status(result[1], result[2])
                elif result[0] == "manifest":
                    self.checking_remote_manifest = False
                    if result[1] is None:
                        self._set_remote_status(False, "Nie można odczytać zdalnego katalogu")
                        messagebox.showerror(
                            "Sprawdzanie aktualizacji nie powiodło się",
                            f"Nie udało się pobrać instrumenty.json:\n{result[4]}",
                            parent=self,
                        )
                    else:
                        self._set_remote_status(True, "Repozytorium danych dostępne")
                        self._handle_remote_manifest(result[1], result[2], result[3])
                elif result[0] == "download":
                    self.checking_remote_manifest = False
                    if result[1] is None:
                        self._set_remote_status(True, "Połączono; pobieranie aktualizacji nie powiodło się")
                        messagebox.showerror("Aktualizacja nie powiodła się", result[2], parent=self)
                    else:
                        self._apply_remote_manifest(*result[1])
        except queue.Empty:
            pass
        if self.winfo_exists():
            self.after(150, self._poll_network_results)

    def _handle_remote_manifest(self, manifest: dict, new_assets: list[dict], changed_files: list[dict]) -> None:
        accepted_assets = []
        if new_assets:
            lines = [f"• {asset['name']} ({asset.get('type', 'Instrument')})" for asset in new_assets]
            if len(lines) > 15:
                lines = lines[:15] + [f"… oraz {len(lines) - 15} więcej"]
            names = "\n".join(lines)
            if messagebox.askyesno(
                "Nowe instrumenty",
                f"Znaleziono nowe instrumenty ({len(new_assets)}):\n\n{names}\n\nDodać je do lokalnego katalogu? Będą dostępne na liście wyboru.",
                parent=self,
            ):
                accepted_assets = new_assets

        new_candidate_file_names = {
            asset["file"] for asset in new_assets if asset.get("file")
        }
        accepted_new_file_names = {
            asset["file"] for asset in accepted_assets if asset.get("file")
        }
        new_file_records = [
            entry for entry in changed_files if entry["name"] in accepted_new_file_names
        ]
        remaining_updates = [
            entry for entry in changed_files if entry["name"] not in new_candidate_file_names
        ]
        accepted_updates = []
        if remaining_updates:
            lines = [f"• {entry['name']}" for entry in remaining_updates]
            if len(lines) > 15:
                lines = lines[:15] + [f"… oraz {len(lines) - 15} więcej"]
            names = "\n".join(lines)
            if messagebox.askyesno(
                "Nowsze pliki danych",
                f"Dostępne są nowsze lub brakujące pliki CSV ({len(remaining_updates)}):\n\n{names}\n\nPobrać i zastąpić lokalne pliki?",
                parent=self,
            ):
                accepted_updates = remaining_updates

        selected_files = {entry["name"]: entry for entry in new_file_records + accepted_updates}
        remote_file_names = {entry["name"] for entry in manifest.get("files", [])}
        missing_new_data = [
            asset["name"] for asset in accepted_assets
            if asset.get("file") and asset["file"] not in remote_file_names
        ]
        if missing_new_data:
            messagebox.showwarning(
                "Brak danych instrumentu",
                "Nie można dodać instrumentów bez pliku CSV w zdalnym katalogu:\n"
                + "\n".join(missing_new_data),
                parent=self,
            )
            accepted_assets = [asset for asset in accepted_assets if asset["name"] not in missing_new_data]

        if not selected_files:
            if accepted_assets:
                self._apply_remote_manifest(manifest, accepted_assets, [])
            elif not new_assets and not changed_files:
                messagebox.showinfo("Brak aktualizacji", "Lokalny katalog i pliki CSV są aktualne.", parent=self)
            return

        self.checking_remote_manifest = True
        self.data_menu.entryconfigure(0, state="disabled")
        self.connection_text.set("Pobieranie zaakceptowanych danych…")
        threading.Thread(
            target=self._download_remote_files,
            args=(manifest, accepted_assets, list(selected_files.values())),
            daemon=True,
        ).start()

    def _download_remote_files(self, manifest: dict, accepted_assets: list[dict], files: list[dict]) -> None:
        try:
            downloaded = {}
            with tempfile.TemporaryDirectory(dir=RESOURCE_DIR) as temporary_directory:
                temporary_root = Path(temporary_directory)
                for entry in files:
                    filename = entry["name"]
                    content = request_bytes(f"{REMOTE_RAW_BASE}/{filename}")
                    if git_blob_sha1(content) != entry["git_blob_sha1"]:
                        raise ValueError(f"Suma kontrolna Git blob nie zgadza się dla {filename}.")
                    temporary_file = temporary_root / filename
                    temporary_file.write_bytes(content)
                    downloaded[filename] = temporary_file
                for filename, temporary_file in downloaded.items():
                    os.replace(temporary_file, RESOURCE_DIR / filename)
            self.network_results.put(("download", (manifest, accepted_assets, files), None))
        except Exception as error:
            self.network_results.put(("download", None, str(error)))

    def _apply_remote_manifest(self, manifest: dict, accepted_assets: list[dict], files: list[dict]) -> None:
        try:
            current_assets = {asset["id"]: asset for asset in self.instrument_config["assets"]}
            for asset in accepted_assets:
                current_assets[asset["id"]] = asset
            self.instrument_config["assets"] = list(current_assets.values())
            updated_names = {entry["name"] for entry in files}
            file_entries = {entry["name"]: entry for entry in self.instrument_config.get("files", [])}
            records_to_save = {entry["name"]: entry for entry in files}
            remote_file_entries = {entry["name"]: entry for entry in manifest.get("files", [])}
            for asset in accepted_assets:
                filename = asset.get("file")
                if filename in remote_file_entries:
                    records_to_save[filename] = remote_file_entries[filename]
            file_entries.update(records_to_save)
            self.instrument_config["files"] = list(file_entries.values())
            discovered_local = discover_local_instruments(RESOURCE_DIR, self.instrument_config)
            validate_instrument_config(self.instrument_config)
            self.assets_by_name = {asset["name"]: asset for asset in self.instrument_config["assets"]}
            self.fx = load_monthly_csv("fx_m.csv", ["EUR", "USD"]).dropna(subset=["EUR", "USD"])
            cpi = load_monthly_csv("cpiyus_m_m.csv", ["Zamkniecie"])["Zamkniecie"].dropna()
            self.cpi_index = ((1 + cpi[cpi > -100] / 100) ** (1 / 12)).cumprod()
            self.closes = {
                name: monthly_close(asset["file"])
                for name, asset in self.assets_by_name.items()
                if asset.get("calculation") == "price"
            }
            previous_default_end = self.default_end
            self.default_end = self.fx.index.max()
            try:
                if self._month(self.end_var.get()) == previous_default_end:
                    self.end_var.set(self.default_end.strftime("%Y-%m"))
            except Exception:
                pass
            self.asset_options = list(self.assets_by_name)
            self.asset_choice.configure(values=self.asset_options)
            self._save_instrument_config()
        except Exception as error:
            self.checking_remote_manifest = False
            self._set_remote_status(True, "Połączono; błąd wczytywania zaktualizowanych danych")
            messagebox.showerror("Błąd aktualizacji danych", str(error), parent=self)
            return

        self.checking_remote_manifest = False
        self._set_remote_status(True, "Repozytorium danych dostępne")
        self._update_analysis(show_errors=False)
        self.status_var.set(
            f"Zaktualizowano lokalny katalog i {len(updated_names)} plików CSV."
        )
        messagebox.showinfo(
            "Aktualizacja zakończona",
            f"Dodano instrumentów: {len(accepted_assets) + len(discovered_local)}\nPobrano plików CSV: {len(updated_names)}",
            parent=self,
        )

    def _build_ui(self) -> None:
        style = ttk.Style(self)
        style.theme_use("clam")
        style.configure("Treeview", rowheight=27, font=("Segoe UI", 9))
        style.configure("Treeview.Heading", font=("Segoe UI", 9, "bold"))
        style.configure("TLabel", background="#f3f5f8", font=("Segoe UI", 9))
        style.configure("Controls.TFrame", background="#f3f5f8")

        # Reserve bottom rows before expandable content is packed.
        status_bar = ttk.Frame(self, padding=(12, 2))
        status_bar.pack(fill=tk.X, side=tk.BOTTOM)
        ttk.Label(
            self,
            text="* przy nazwie instrumentu oznacza brak uwzględnienia wypłat. Korekta inflacyjna jest szacunkowa (CPI z pliku to roczne wskaźniki).",
            wraplength=1500,
        ).pack(side=tk.BOTTOM, anchor="w", padx=16, pady=(0, 4))
        self.status_var = tk.StringVar(value="")
        ttk.Label(self, textvariable=self.status_var, wraplength=1500).pack(
            side=tk.BOTTOM, anchor="w", padx=16, pady=(0, 2)
        )

        ttk.Label(self, text="Wartość inwestycji", font=("Segoe UI", 17, "bold")).pack(
            anchor="w", padx=16, pady=(10, 2)
        )

        controls = ttk.Frame(self, style="Controls.TFrame", padding=(14, 6))
        controls.pack(fill=tk.X)
        start_group = ttk.LabelFrame(controls, text="Od", padding=4)
        start_group.grid(row=0, column=0, sticky="w", padx=(0, 8))
        self.start_var = tk.StringVar(value=self.default_start.strftime("%Y-%m"))
        ttk.Entry(start_group, textvariable=self.start_var, width=9).pack(side=tk.LEFT)
        ttk.Button(
            start_group,
            text="📅",
            width=3,
            command=lambda: self._open_month_picker(self.start_var),
        ).pack(side=tk.LEFT, padx=(4, 0))

        end_group = ttk.LabelFrame(controls, text="Do", padding=4)
        end_group.grid(row=0, column=1, sticky="w", padx=(0, 8))
        self.end_var = tk.StringVar(value=self.default_end.strftime("%Y-%m"))
        ttk.Entry(end_group, textvariable=self.end_var, width=9).pack(side=tk.LEFT)
        ttk.Button(
            end_group,
            text="📅",
            width=3,
            command=lambda: self._open_month_picker(self.end_var),
        ).pack(side=tk.LEFT, padx=(4, 0))

        amount_group = ttk.LabelFrame(controls, text="Kwota", padding=4)
        amount_group.grid(row=0, column=2, sticky="w", padx=(0, 8))
        self.amount_var = tk.StringVar(value=f"{INITIAL_USD:.2f}")
        ttk.Entry(amount_group, textvariable=self.amount_var, width=13).pack(side=tk.LEFT)
        self.currency_var = tk.StringVar(value="USD")
        ttk.Combobox(
            amount_group, textvariable=self.currency_var, values=CURRENCY_TABS, width=6, state="readonly"
        ).pack(side=tk.LEFT, padx=(4, 0))
        ttk.Button(controls, text="Aktualizuj", command=self._update_analysis).grid(row=0, column=3)

        ttk.Label(controls, text="Aktywo:").grid(row=1, column=0, sticky="w", padx=(0, 4), pady=(8, 0))
        self.asset_choice_var = tk.StringVar(value=self.asset_options[0])
        self.asset_choice = ttk.Combobox(
            controls,
            textvariable=self.asset_choice_var,
            values=self.asset_options,
            width=30,
            state="readonly",
        )
        self.asset_choice.grid(row=1, column=1, columnspan=2, sticky="w", pady=(8, 0))
        ttk.Button(controls, text="Dodaj do porównania", command=self._add_asset).grid(
            row=1, column=3, padx=(10, 4), pady=(8, 0)
        )
        ttk.Button(controls, text="Usuń z porównania", command=self._remove_asset).grid(
            row=1, column=4, padx=(4, 0), pady=(8, 0)
        )
        controls.columnconfigure(10, weight=1)

        self.pages = ttk.Notebook(self)
        self.pages.pack(fill=tk.BOTH, expand=True, padx=12, pady=(0, 6))
        self.columns = TABLE_COLUMNS
        self.copy_menu = tk.Menu(self, tearoff=False)
        self.copy_menu.add_command(label="Kopiuj komórkę", command=self._copy_active_cell)
        self.copy_menu.add_command(label="Kopiuj cały wiersz", command=self._copy_active_row)

        for curr in CURRENCY_TABS:
            tab_frame = ttk.Frame(self.pages, padding=4)
            self.pages.add(tab_frame, text=TABLE_COLUMN_CONFIG[curr]["tab_title"])
            self.tables[curr] = self._create_instrument_table(tab_frame, curr)
        self.table = self.tables["USD"]

        chart_frame = ttk.Frame(self.pages, padding=4)
        self.pages.add(chart_frame, text="Wykres")
        chart_controls = ttk.Frame(chart_frame, padding=(4, 2))
        chart_controls.pack(fill=tk.X)
        ttk.Label(chart_controls, text="Waluta wykresu:").pack(side=tk.LEFT, padx=(0, 6))
        self.chart_currency_var = tk.StringVar(value="USD")
        chart_currency_box = ttk.Combobox(
            chart_controls, textvariable=self.chart_currency_var, values=CURRENCY_TABS, width=6, state="readonly"
        )
        chart_currency_box.pack(side=tk.LEFT)
        chart_currency_box.bind("<<ComboboxSelected>>", lambda _event: self._draw_plot())

        self.figure = Figure(figsize=(8, 6), dpi=100, facecolor="white")
        self.axes = self.figure.add_subplot(111)
        self.chart = FigureCanvasTkAgg(self.figure, master=chart_frame)
        self.chart.get_tk_widget().pack(fill=tk.BOTH, expand=True)

        self.connection_dot = tk.Canvas(
            status_bar, width=14, height=14, highlightthickness=0, background="#f3f5f8"
        )
        self.connection_dot.pack(side=tk.LEFT, padx=(2, 5))
        self.connection_indicator = self.connection_dot.create_oval(
            2, 2, 12, 12, fill="#9299a3", outline="#9299a3"
        )
        self.connection_text = tk.StringVar(value="Brak sprawdzenia połączenia")
        ttk.Label(status_bar, textvariable=self.connection_text).pack(side=tk.LEFT, padx=(0, 14))
        ttk.Label(
            status_bar,
            text=f"Wersja {APP_VERSION} | Dane: {RESOURCE_DIR}",
        ).pack(side=tk.LEFT, fill=tk.X, expand=True)

    def _create_instrument_table(self, parent: ttk.Frame, target_currency: str) -> ttk.Treeview:
        table = ttk.Treeview(parent, columns=self.columns, show="headings")
        headers = dict(TABLE_COLUMN_CONFIG[target_currency]["headers"])
        self.table_headers[target_currency] = headers
        widths = {
            "plot": 78,
            "asset": 175,
            "start": 78,
            "start_ref": 105,
            "end_date": 78,
            "end_main": 115,
            "end_secondary": 115,
            "real_usd": 115,
            "return": 105,
        }
        for column in self.columns:
            heading_command = (
                self._toggle_all_plot
                if column == "plot"
                else lambda curr=target_currency, selected=column: self._sort_column(curr, selected)
            )
            heading_text = "☑ Wykres" if column == "plot" else headers[column]
            table.heading(column, text=heading_text, command=heading_command)
            table.column(
                column,
                width=widths[column],
                minwidth=64 if column == "plot" else 70,
                anchor="center" if column == "plot" else ("w" if column == "asset" else "e"),
            )
        table.bind("<Button-1>", lambda event, curr=target_currency: self._on_table_click(curr, event))
        table.bind("<Button-3>", lambda event, curr=target_currency: self._show_table_context_menu(curr, event))
        table.bind("<Control-c>", lambda event, curr=target_currency: self._copy_cell_shortcut(curr, event))
        table.bind("<Control-C>", lambda event, curr=target_currency: self._copy_cell_shortcut(curr, event))
        table.bind("<Control-Shift-c>", lambda event, curr=target_currency: self._copy_row_shortcut(curr, event))
        table.bind("<Control-Shift-C>", lambda event, curr=target_currency: self._copy_row_shortcut(curr, event))
        y_scroll = ttk.Scrollbar(parent, orient=tk.VERTICAL, command=table.yview)
        x_scroll = ttk.Scrollbar(parent, orient=tk.HORIZONTAL, command=table.xview)
        table.configure(yscrollcommand=y_scroll.set, xscrollcommand=x_scroll.set)
        table.grid(row=0, column=0, sticky="nsew")
        y_scroll.grid(row=0, column=1, sticky="ns")
        x_scroll.grid(row=1, column=0, sticky="ew")
        parent.rowconfigure(0, weight=1)
        parent.columnconfigure(0, weight=1)
        return table

    @staticmethod
    def _month(value: str) -> pd.Timestamp:
        return pd.Period(value.strip(), freq="M").to_timestamp("M")

    def _open_month_picker(self, target: tk.StringVar) -> None:
        try:
            current = pd.Period(target.get().strip(), freq="M")
            initial_year, initial_month = current.year, current.month
        except Exception:
            initial_year, initial_month = self.default_start.year, self.default_start.month

        picker = tk.Toplevel(self)
        picker.title("Wybierz miesiąc")
        picker.transient(self)
        picker.resizable(False, False)
        picker.grab_set()
        year_var = tk.StringVar(value=str(initial_year))
        months = (
            "Styczeń", "Luty", "Marzec", "Kwiecień", "Maj", "Czerwiec",
            "Lipiec", "Sierpień", "Wrzesień", "Październik", "Listopad", "Grudzień",
        )

        year_row = ttk.Frame(picker, padding=(10, 10, 10, 4))
        year_row.pack(fill=tk.X)
        ttk.Label(year_row, text="Rok:").pack(side=tk.LEFT, padx=(0, 6))
        ttk.Spinbox(year_row, from_=1900, to=2100, textvariable=year_var, width=8).pack(side=tk.LEFT)

        month_frame = ttk.Frame(picker, padding=8)
        month_frame.pack()

        def choose_month(month_number: int) -> None:
            try:
                year = int(year_var.get())
                if not 1900 <= year <= 2100:
                    raise ValueError
            except ValueError:
                messagebox.showerror("Nieprawidłowy rok", "Wybierz rok z zakresu 1900–2100.", parent=picker)
                return
            target.set(f"{year:04d}-{month_number:02d}")
            picker.destroy()

        for month_number, month_name in enumerate(months, start=1):
            button = ttk.Button(
                month_frame,
                text=month_name,
                command=lambda selected=month_number: choose_month(selected),
                width=13,
            )
            button.grid(row=(month_number - 1) // 3, column=(month_number - 1) % 3, padx=3, pady=3)
            if month_number == initial_month:
                button.focus_set()

        ttk.Button(picker, text="Anuluj", command=picker.destroy).pack(pady=(2, 10))
        picker.bind("<Escape>", lambda _event: picker.destroy())

    def _calculate_asset(self, name: str, start: pd.Timestamp, end: pd.Timestamp, amount: float, currency: str) -> pd.Series:
        return compute_asset_series(
            name=name,
            asset=self.assets_by_name[name],
            close_series=self.closes.get(name),
            fx=self.fx,
            start=start,
            end=end,
            amount=amount,
            currency=currency,
        )

    def _update_analysis(self, show_errors: bool = True) -> None:
        try:
            start = self._month(self.start_var.get())
            end = self._month(self.end_var.get())
            if end > self.fx.index.max():
                raise ValueError(f"Dostępne dane kończą się w {self.fx.index.max():%Y-%m}.")
            if start > end:
                raise ValueError("Data początkowa nie może być późniejsza niż końcowa.")
            amount_text = self.amount_var.get().strip().replace(" ", "")
            if "," in amount_text and "." in amount_text:
                amount_text = amount_text.replace(",", "")
            else:
                amount_text = amount_text.replace(",", ".")
            amount = float(amount_text)
            if amount <= 0:
                raise ValueError("Kwota musi być większa od zera.")
            currency = self.currency_var.get()
            if currency not in CURRENCY_TABS:
                raise ValueError("Wybierz walutę USD, PLN albo EUR.")

            requested_assets = list(self.comparison_assets)
            self.value_series = {}
            rows_by_currency: dict[str, list[tuple]] = {curr: [] for curr in CURRENCY_TABS}
            for name in requested_assets:
                series = self._calculate_asset(name, start, end, amount, currency).dropna()
                if series.empty:
                    continue
                valid_for_all = True
                per_currency_rows = {}
                for curr in CURRENCY_TABS:
                    row = summarize_asset(
                        name=name,
                        series=series,
                        fx=self.fx,
                        cpi_index=self.cpi_index,
                        amount=amount,
                        input_currency=currency,
                        target_currency=curr,
                    )
                    if row is None:
                        valid_for_all = False
                        break
                    per_currency_rows[curr] = row
                if not valid_for_all:
                    continue
                self.value_series[name] = series
                for curr in CURRENCY_TABS:
                    rows_by_currency[curr].append(per_currency_rows[curr])

            if not self.value_series:
                raise ValueError("Brak danych dla wybranego zakresu dat.")
            for curr in CURRENCY_TABS:
                rows_by_currency[curr].sort(key=lambda row: row[7], reverse=True)
                self._populate_table(curr, rows_by_currency[curr])
            self._sync_plot_checkboxes()
            self._draw_plot()
            self.status_var.set(
                f"Kwota początkowa: {amount:,.2f} {currency}. "
                f"Zakres wybrany: {start:%Y-%m} – {end:%Y-%m}."
            )
        except Exception as error:
            if show_errors:
                messagebox.showerror("Nie można zaktualizować analizy", str(error), parent=self)
            else:
                self.status_var.set(str(error))

    def _save_instrument_config(self) -> None:
        self.instrument_config["comparison_assets"] = self.comparison_assets
        save_json_atomic(RESOURCE_DIR / "instrumenty.json", self.instrument_config)

    def _add_asset(self) -> None:
        name = self.asset_choice_var.get()
        if not name:
            return
        if name in self.comparison_assets:
            self.status_var.set(f"{name} jest już w porównaniu.")
            return
        self.comparison_assets.append(name)
        self.asset_vars.setdefault(name, True)
        self._save_instrument_config()
        self._update_analysis()

    def _remove_asset(self) -> None:
        name = self.asset_choice_var.get()
        if not name or name not in self.comparison_assets:
            self.status_var.set("Wybierz aktywo znajdujące się w porównaniu.")
            return
        self.comparison_assets.remove(name)
        self._save_instrument_config()
        self._update_analysis()

    def _populate_table(self, target_currency: str, rows: list[tuple]) -> None:
        table = self.tables[target_currency]
        table.delete(*table.get_children())
        for name, start_date, end_date, start_ref, end_main, end_secondary, real_usd, return_pct in rows:
            self.asset_vars.setdefault(name, True)
            display_return = 0.0 if abs(return_pct) < 0.005 else return_pct
            table.insert(
                "",
                tk.END,
                values=(
                    "☑" if self.asset_vars[name] else "☐",
                    name,
                    start_date.strftime("%Y-%m"),
                    f"{start_ref:,.2f}",
                    end_date.strftime("%Y-%m"),
                    f"{end_main:,.2f}",
                    f"{end_secondary:,.2f}",
                    "—" if pd.isna(real_usd) else f"{real_usd:,.2f}",
                    f"{display_return:+,.2f}%",
                ),
            )

    def _draw_plot(self) -> None:
        self.axes.clear()
        chart_currency = self.chart_currency_var.get() if hasattr(self, "chart_currency_var") else "USD"
        any_line = False
        for name, series in self.value_series.items():
            if self.asset_vars.get(name, True):
                plotted = convert_series_currency(series, self.fx, chart_currency)
                self.axes.plot(plotted.index, plotted.values, label=name, linewidth=1.6)
                any_line = True

        formatters = {
            "USD": "${x:,.0f}",
            "PLN": "{x:,.0f} zł",
            "EUR": "€{x:,.0f}",
        }
        self.axes.set_title(f"Wartość inwestycji w czasie ({chart_currency})")
        self.axes.set_xlabel("Data")
        self.axes.set_ylabel(f"Wartość portfela ({chart_currency})")
        self.axes.yaxis.set_major_formatter(StrMethodFormatter(formatters.get(chart_currency, "{x:,.0f}")))
        self.axes.grid(True, alpha=0.25)
        if any_line:
            self.axes.legend(loc="best", fontsize="small")
        else:
            self.axes.text(0.5, 0.5, "Wybierz co najmniej jedno aktywo", ha="center", va="center", transform=self.axes.transAxes)
        self.figure.tight_layout()
        self.chart.draw_idle()

    def _sync_plot_checkboxes(self) -> None:
        all_checked = bool(self.value_series) and all(
            self.asset_vars.get(name, True) for name in self.value_series
        )
        header_text = "☑ Wykres" if all_checked else "☐ Wykres"
        for table in self.tables.values():
            table.heading("plot", text=header_text)
            for item_id in table.get_children(""):
                name = table.set(item_id, "asset")
                table.set(item_id, "plot", "☑" if self.asset_vars.get(name, True) else "☐")

    def _toggle_all_plot(self) -> None:
        if not self.value_series:
            return
        all_checked = all(self.asset_vars.get(name, True) for name in self.value_series)
        new_state = not all_checked
        for name in self.value_series:
            self.asset_vars[name] = new_state
        self._sync_plot_checkboxes()
        self._draw_plot()

    def _on_table_click(self, target_currency: str, event: tk.Event):
        table = self.tables[target_currency]
        row_id = table.identify_row(event.y)
        column_id = table.identify_column(event.x)
        if row_id and column_id.startswith("#"):
            column_index = int(column_id[1:]) - 1
            if 0 <= column_index < len(self.columns):
                self._active_cell = (target_currency, row_id, self.columns[column_index])
        if row_id and column_id == "#1":
            name = table.set(row_id, "asset")
            self.asset_vars[name] = not self.asset_vars.get(name, True)
            self._sync_plot_checkboxes()
            self._draw_plot()
            return "break"
        return None

    def _export_table_excel(self) -> None:
        output = filedialog.asksaveasfilename(
            parent=self,
            title="Eksportuj instrumenty do Excela",
            defaultextension=".xlsx",
            initialfile="porownanie_inwestycji.xlsx",
            filetypes=[("Excel Workbook", "*.xlsx")],
        )
        if not output:
            return

        export_columns = [column for column in self.columns if column != "plot"]
        numeric_styles = {
            "start_ref": 1,
            "end_main": 1,
            "end_secondary": 1,
            "real_usd": 1,
            "return": 2,
        }
        main_ns = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
        office_rel_ns = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
        package_rel_ns = "http://schemas.openxmlformats.org/package/2006/relationships"
        content_ns = "http://schemas.openxmlformats.org/package/2006/content-types"
        ET.register_namespace("", main_ns)
        ET.register_namespace("r", office_rel_ns)

        def tag(namespace: str, name: str) -> str:
            return f"{{{namespace}}}{name}"

        content_types = ET.Element(tag(content_ns, "Types"))
        ET.SubElement(content_types, tag(content_ns, "Default"), {"Extension": "rels", "ContentType": "application/vnd.openxmlformats-package.relationships+xml"})
        ET.SubElement(content_types, tag(content_ns, "Default"), {"Extension": "xml", "ContentType": "application/xml"})
        ET.SubElement(content_types, tag(content_ns, "Override"), {"PartName": "/xl/workbook.xml", "ContentType": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"})
        for index in range(1, len(CURRENCY_TABS) + 1):
            ET.SubElement(content_types, tag(content_ns, "Override"), {"PartName": f"/xl/worksheets/sheet{index}.xml", "ContentType": "application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"})
        ET.SubElement(content_types, tag(content_ns, "Override"), {"PartName": "/xl/styles.xml", "ContentType": "application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"})

        root_rels = ET.Element(tag(package_rel_ns, "Relationships"))
        ET.SubElement(root_rels, tag(package_rel_ns, "Relationship"), {
            "Id": "rId1",
            "Type": "http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument",
            "Target": "xl/workbook.xml",
        })

        workbook = ET.Element(tag(main_ns, "workbook"))
        sheets = ET.SubElement(workbook, tag(main_ns, "sheets"))
        workbook_rels = ET.Element(tag(package_rel_ns, "Relationships"))
        for index, curr in enumerate(CURRENCY_TABS, start=1):
            rel_id = f"rId{index}"
            ET.SubElement(sheets, tag(main_ns, "sheet"), {
                "name": TABLE_COLUMN_CONFIG[curr]["sheet_name"],
                "sheetId": str(index),
                tag(office_rel_ns, "id"): rel_id,
            })
            ET.SubElement(workbook_rels, tag(package_rel_ns, "Relationship"), {
                "Id": rel_id,
                "Type": "http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet",
                "Target": f"worksheets/sheet{index}.xml",
            })
        ET.SubElement(workbook_rels, tag(package_rel_ns, "Relationship"), {
            "Id": f"rId{len(CURRENCY_TABS) + 1}",
            "Type": "http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles",
            "Target": "styles.xml",
        })

        styles = ET.Element(tag(main_ns, "styleSheet"))
        num_fmts = ET.SubElement(styles, tag(main_ns, "numFmts"), {"count": "2"})
        ET.SubElement(num_fmts, tag(main_ns, "numFmt"), {"numFmtId": "164", "formatCode": "#,##0.00"})
        ET.SubElement(num_fmts, tag(main_ns, "numFmt"), {"numFmtId": "165", "formatCode": "+#,##0.00%;-#,##0.00%"})
        fonts = ET.SubElement(styles, tag(main_ns, "fonts"), {"count": "2"})
        ET.SubElement(ET.SubElement(fonts, tag(main_ns, "font")), tag(main_ns, "sz"), {"val": "11"})
        ET.SubElement(fonts[0], tag(main_ns, "name"), {"val": "Calibri"})
        bold_font = ET.SubElement(fonts, tag(main_ns, "font"))
        ET.SubElement(bold_font, tag(main_ns, "b"))
        ET.SubElement(bold_font, tag(main_ns, "sz"), {"val": "11"})
        ET.SubElement(bold_font, tag(main_ns, "name"), {"val": "Calibri"})
        fills = ET.SubElement(styles, tag(main_ns, "fills"), {"count": "2"})
        ET.SubElement(ET.SubElement(fills, tag(main_ns, "fill")), tag(main_ns, "patternFill"), {"patternType": "none"})
        ET.SubElement(ET.SubElement(fills, tag(main_ns, "fill")), tag(main_ns, "patternFill"), {"patternType": "gray125"})
        borders = ET.SubElement(styles, tag(main_ns, "borders"), {"count": "1"})
        ET.SubElement(borders, tag(main_ns, "border"))
        cell_style_xfs = ET.SubElement(styles, tag(main_ns, "cellStyleXfs"), {"count": "1"})
        ET.SubElement(cell_style_xfs, tag(main_ns, "xf"), {"numFmtId": "0", "fontId": "0", "fillId": "0", "borderId": "0"})
        cell_xfs = ET.SubElement(styles, tag(main_ns, "cellXfs"), {"count": "4"})
        for num_fmt_id, font_id in (("0", "0"), ("164", "0"), ("165", "0"), ("0", "1")):
            ET.SubElement(cell_xfs, tag(main_ns, "xf"), {
                "numFmtId": num_fmt_id,
                "fontId": font_id,
                "fillId": "0",
                "borderId": "0",
                "xfId": "0",
                "applyNumberFormat": "1" if num_fmt_id != "0" else "0",
            })
        cell_styles = ET.SubElement(styles, tag(main_ns, "cellStyles"), {"count": "1"})
        ET.SubElement(cell_styles, tag(main_ns, "cellStyle"), {"name": "Normal", "xfId": "0", "builtinId": "0"})

        worksheets: list[ET.Element] = []
        for curr in CURRENCY_TABS:
            table = self.tables[curr]
            headers = self.table_headers[curr]
            worksheet = ET.Element(tag(main_ns, "worksheet"))
            sheet_data = ET.SubElement(worksheet, tag(main_ns, "sheetData"))
            export_rows = [
                [headers[column] for column in export_columns],
                *[
                    [table.set(item_id, column) for column in export_columns]
                    for item_id in table.get_children("")
                ],
            ]
            for row_number, values in enumerate(export_rows, start=1):
                row_element = ET.SubElement(sheet_data, tag(main_ns, "row"), {"r": str(row_number)})
                for column_number, (column, value) in enumerate(zip(export_columns, values), start=1):
                    cell_ref = f"{excel_column_name(column_number)}{row_number}"
                    if row_number == 1:
                        cell = ET.SubElement(row_element, tag(main_ns, "c"), {"r": cell_ref, "t": "inlineStr", "s": "3"})
                        inline = ET.SubElement(cell, tag(main_ns, "is"))
                        ET.SubElement(inline, tag(main_ns, "t")).text = value
                    elif column in numeric_styles:
                        cell = ET.SubElement(row_element, tag(main_ns, "c"), {"r": cell_ref, "s": str(numeric_styles[column])})
                        clean_value = value.strip().replace(",", "").replace("%", "").replace("+", "")
                        if clean_value and clean_value != "—":
                            number = float(clean_value)
                            if column == "return":
                                number /= 100
                            ET.SubElement(cell, tag(main_ns, "v")).text = repr(number)
                    else:
                        cell = ET.SubElement(row_element, tag(main_ns, "c"), {"r": cell_ref, "t": "inlineStr"})
                        inline = ET.SubElement(cell, tag(main_ns, "is"))
                        ET.SubElement(inline, tag(main_ns, "t")).text = value
            worksheets.append(worksheet)

        try:
            with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as workbook_file:
                workbook_file.writestr("[Content_Types].xml", ET.tostring(content_types, encoding="utf-8", xml_declaration=True))
                workbook_file.writestr("_rels/.rels", ET.tostring(root_rels, encoding="utf-8", xml_declaration=True))
                workbook_file.writestr("xl/workbook.xml", ET.tostring(workbook, encoding="utf-8", xml_declaration=True))
                workbook_file.writestr("xl/_rels/workbook.xml.rels", ET.tostring(workbook_rels, encoding="utf-8", xml_declaration=True))
                workbook_file.writestr("xl/styles.xml", ET.tostring(styles, encoding="utf-8", xml_declaration=True))
                for index, worksheet in enumerate(worksheets, start=1):
                    workbook_file.writestr(
                        f"xl/worksheets/sheet{index}.xml",
                        ET.tostring(worksheet, encoding="utf-8", xml_declaration=True),
                    )
        except Exception as error:
            messagebox.showerror("Błąd eksportu", f"Nie udało się zapisać pliku Excel:\n{error}", parent=self)
            return
        messagebox.showinfo("Eksport zakończony", f"Zapisano instrumenty (USD, PLN, EUR) do pliku:\n{output}", parent=self)

    def _export_chart_jpg(self) -> None:
        output = filedialog.asksaveasfilename(
            parent=self,
            title="Eksportuj wykres do JPG",
            defaultextension=".jpg",
            initialfile="wykres_inwestycji.jpg",
            filetypes=[("JPEG image", "*.jpg *.jpeg")],
        )
        if not output:
            return
        try:
            self.figure.savefig(output, format="jpg", dpi=300, bbox_inches="tight", facecolor="white")
        except Exception as error:
            messagebox.showerror("Błąd eksportu", f"Nie udało się zapisać wykresu:\n{error}", parent=self)
            return
        messagebox.showinfo("Eksport zakończony", f"Zapisano wykres do pliku:\n{output}", parent=self)

    def _show_table_context_menu(self, target_currency: str, event: tk.Event):
        table = self.tables[target_currency]
        row_id = table.identify_row(event.y)
        column_id = table.identify_column(event.x)
        if not row_id or not column_id.startswith("#"):
            return
        column_index = int(column_id[1:]) - 1
        if not 0 <= column_index < len(self.columns):
            return
        self._active_cell = (target_currency, row_id, self.columns[column_index])
        table.selection_set(row_id)
        table.focus(row_id)
        self.copy_menu.tk_popup(event.x_root, event.y_root)

    def _copy_to_clipboard(self, text: str, message: str) -> None:
        self.clipboard_clear()
        self.clipboard_append(text)
        self.update_idletasks()
        self.status_var.set(message)

    def _active_table_and_row(self, target_currency: str | None = None) -> tuple[str, ttk.Treeview, str] | None:
        curr = target_currency
        if curr is None:
            current_index = self.pages.index(self.pages.select()) if self.pages.tabs() else 0
            curr = CURRENCY_TABS[current_index] if current_index < len(CURRENCY_TABS) else (
                self._active_cell[0] if self._active_cell else "USD"
            )
        table = self.tables[curr]
        focused = table.focus()
        if focused:
            return curr, table, focused
        selection = table.selection()
        if selection:
            return curr, table, selection[0]
        if self._active_cell and self._active_cell[0] == curr:
            return curr, table, self._active_cell[1]
        return None

    def _copy_active_cell(self, target_currency: str | None = None) -> None:
        active = self._active_table_and_row(target_currency)
        if not active:
            return
        curr, table, row_id = active
        column = self._active_cell[2] if self._active_cell and self._active_cell[0] == curr else "asset"
        if column == "plot":
            return
        value = table.set(row_id, column)
        self._copy_to_clipboard(value, f"Skopiowano komórkę: {value}")

    def _copy_active_row(self, target_currency: str | None = None) -> None:
        active = self._active_table_and_row(target_currency)
        if not active:
            return
        _curr, table, row_id = active
        values = [table.set(row_id, column) for column in self.columns if column != "plot"]
        self._copy_to_clipboard("\t".join(values), "Skopiowano cały wiersz do schowka.")

    def _copy_cell_shortcut(self, target_currency: str, _event: tk.Event):
        self._copy_active_cell(target_currency)
        return "break"

    def _copy_row_shortcut(self, target_currency: str, _event: tk.Event):
        self._copy_active_row(target_currency)
        return "break"

    def _sort_column(self, target_currency: str, column: str) -> None:
        table = self.tables[target_currency]
        reverse = self._sort_reverse.get((target_currency, column), False)

        def key(item_id: str):
            value = table.set(item_id, column).strip()
            if column in {"start_ref", "end_main", "end_secondary", "real_usd", "return"}:
                return float(value.replace(",", "").replace("%", "").replace("+", "").replace("—", "nan"))
            return value.casefold()

        items = list(table.get_children(""))
        items.sort(key=key, reverse=reverse)
        for index, item in enumerate(items):
            table.move(item, "", index)
        self._sort_reverse[(target_currency, column)] = not reverse


if __name__ == "__main__":
    InvestmentApp().mainloop()
