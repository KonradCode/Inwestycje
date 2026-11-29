from __future__ import annotations

import csv
import hashlib
import json
import os
import queue
import shutil
import sys
import tempfile
import threading
import tkinter as tk
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
import zipfile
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
VERSION_CANDIDATES = (RESOURCE_DIR / "VERSION", BUNDLE_DIR / "VERSION", APP_DIR / "VERSION")
VERSION_FILE = next((path for path in VERSION_CANDIDATES if path.is_file()), VERSION_CANDIDATES[0])
APP_VERSION = VERSION_FILE.read_text(encoding="utf-8").strip() if VERSION_FILE.exists() else "0.1"
INITIAL_USD = 1000.0


def initialize_writable_data_dir() -> Path:
    if not getattr(sys, "frozen", False):
        return RESOURCE_DIR
    if not (LOCAL_DATA_DIR / "instrumenty.json").is_file():
        LOCAL_DATA_DIR.mkdir(parents=True, exist_ok=True)
        for source in RESOURCE_DIR.iterdir():
            if source.is_file() and source.suffix.lower() in {".csv", ".json"}:
                shutil.copy2(source, LOCAL_DATA_DIR / source.name)
    return LOCAL_DATA_DIR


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


def request_bytes(url: str, timeout: float = 10.0, method: str = "GET") -> bytes:
    request = urllib.request.Request(
        url,
        method=method,
        headers={"User-Agent": "AnalizatorInwestycyjny"},
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return response.read() if method != "HEAD" else b""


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


class InvestmentApp(tk.Tk):
    def __init__(self) -> None:
        super().__init__()
        global RESOURCE_DIR
        RESOURCE_DIR = initialize_writable_data_dir()
        self.instrument_config = load_instrument_config(RESOURCE_DIR)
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
        self._sort_reverse: dict[str, bool] = {}
        self._active_cell: tuple[str, str] | None = None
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
        export_menu.add_command(label="Tabela do Excela (.xlsx)", command=self._export_table_excel)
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
        menu_bar.add_cascade(label="Dane", menu=self.data_menu)
        self.config(menu=menu_bar)
        self.bind("<Escape>", lambda _event: self.destroy())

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
            local_manifest = load_instrument_config(RESOURCE_DIR)
            local_ids = {asset["id"] for asset in local_manifest["assets"]}
            remote_assets = manifest["assets"]
            new_assets = [asset for asset in remote_assets if asset["id"] not in local_ids]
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
            names = "\n".join(f"• {asset['name']} ({asset.get('type', 'Instrument')})" for asset in new_assets)
            if messagebox.askyesno(
                "Nowe instrumenty",
                f"Znaleziono nowe instrumenty:\n\n{names}\n\nDodać je do lokalnego katalogu? Będą dostępne na liście wyboru.",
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
            names = "\n".join(f"• {entry['name']}" for entry in remaining_updates)
            if messagebox.askyesno(
                "Nowsze pliki danych",
                f"Dostępne są nowsze lub brakujące pliki CSV:\n\n{names}\n\nPobrać i zastąpić lokalne pliki?",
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
        self.checking_remote_manifest = False
        self._set_remote_status(True, "Repozytorium danych dostępne")
        self._update_analysis(show_errors=False)
        self.status_var.set(
            f"Zaktualizowano lokalny katalog i {len(updated_names)} plików CSV."
        )
        messagebox.showinfo(
            "Aktualizacja zakończona",
            f"Dodano instrumentów: {len(accepted_assets)}\nPobrano plików CSV: {len(updated_names)}",
            parent=self,
        )

    def _build_ui(self) -> None:
        style = ttk.Style(self)
        style.theme_use("clam")
        style.configure("Treeview", rowheight=27, font=("Segoe UI", 9))
        style.configure("Treeview.Heading", font=("Segoe UI", 9, "bold"))
        style.configure("TLabel", background="#f3f5f8", font=("Segoe UI", 9))
        style.configure("Controls.TFrame", background="#f3f5f8")

        # Reserve the bottom row before expandable content is packed.
        status_bar = ttk.Frame(self, padding=(12, 2))
        status_bar.pack(fill=tk.X, side=tk.BOTTOM)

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
            amount_group, textvariable=self.currency_var, values=("USD", "PLN"), width=6, state="readonly"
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
        table_frame = ttk.Frame(self.pages, padding=4)
        chart_frame = ttk.Frame(self.pages, padding=4)
        self.pages.add(table_frame, text="Tabela")
        self.pages.add(chart_frame, text="Wykres")

        self.columns = ("plot", "asset", "start", "start_pln", "end_date", "end_usd", "end_pln", "real_usd", "return")
        self.table = ttk.Treeview(table_frame, columns=self.columns, show="headings")
        headers = {
            "plot": "Wykres",
            "asset": "Instrument",
            "start": "Początek",
            "start_pln": "Start (PLN)",
            "end_date": "Koniec",
            "end_usd": "Koniec (USD)",
            "end_pln": "Koniec (PLN)",
            "real_usd": "USD realnie*",
            "return": "Zwrot",
        }
        self.table_headers = headers
        widths = {"plot": 58, "asset": 175, "start": 78, "start_pln": 105, "end_date": 78, "end_usd": 115, "end_pln": 115, "real_usd": 115, "return": 100}
        for column in self.columns:
            self.table.heading(
                column,
                text=headers[column],
                command=lambda selected=column: self._sort_column(selected),
            )
            self.table.column(column, width=widths[column], minwidth=45 if column == "plot" else 70, anchor="center" if column == "plot" else ("w" if column == "asset" else "e"))
        self.table.bind("<Button-1>", self._on_table_click)
        self.table.bind("<Button-3>", self._show_table_context_menu)
        self.table.bind("<Control-c>", self._copy_cell_shortcut)
        self.table.bind("<Control-C>", self._copy_cell_shortcut)
        self.table.bind("<Control-Shift-c>", self._copy_row_shortcut)
        self.table.bind("<Control-Shift-C>", self._copy_row_shortcut)
        self.copy_menu = tk.Menu(self, tearoff=False)
        self.copy_menu.add_command(label="Kopiuj komórkę", command=self._copy_active_cell)
        self.copy_menu.add_command(label="Kopiuj cały wiersz", command=self._copy_active_row)
        y_scroll = ttk.Scrollbar(table_frame, orient=tk.VERTICAL, command=self.table.yview)
        x_scroll = ttk.Scrollbar(table_frame, orient=tk.HORIZONTAL, command=self.table.xview)
        self.table.configure(yscrollcommand=y_scroll.set, xscrollcommand=x_scroll.set)
        self.table.grid(row=0, column=0, sticky="nsew")
        y_scroll.grid(row=0, column=1, sticky="ns")
        x_scroll.grid(row=1, column=0, sticky="ew")
        table_frame.rowconfigure(0, weight=1)
        table_frame.columnconfigure(0, weight=1)

        self.figure = Figure(figsize=(8, 6), dpi=100, facecolor="white")
        self.axes = self.figure.add_subplot(111)
        self.chart = FigureCanvasTkAgg(self.figure, master=chart_frame)
        self.chart.get_tk_widget().pack(fill=tk.BOTH, expand=True)

        self.status_var = tk.StringVar(value="")
        ttk.Label(self, textvariable=self.status_var, wraplength=1500).pack(
            anchor="w", padx=16, pady=(0, 2)
        )
        ttk.Label(
            self,
            text="* przy nazwie instrumentu oznacza brak uwzględnienia wypłat. Korekta inflacyjna jest szacunkowa (CPI z pliku to roczne wskaźniki).",
            wraplength=1500,
        ).pack(anchor="w", padx=16, pady=(0, 4))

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
            text=f"Wersja {APP_VERSION} | Katalog uruchomienia: {EXECUTABLE_DIR}",
        ).pack(side=tk.LEFT, fill=tk.X, expand=True)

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
        start = max(start, self.fx.index.min())
        usd_rate = self.fx["USD"]
        period_fx = self.fx.loc[(self.fx.index >= start) & (self.fx.index <= end)]

        calculation = self.assets_by_name[name].get("calculation")
        if calculation == "cash_usd":
            if period_fx.empty:
                return pd.Series(dtype=float, name=name)
            initial_usd = amount if currency == "USD" else amount / float(period_fx["USD"].iloc[0])
            return pd.Series(initial_usd, index=period_fx.index, name=name)

        if calculation == "cash_pln":
            period_fx = period_fx.dropna(subset=["USD"])
            if period_fx.empty:
                return pd.Series(dtype=float, name=name)
            initial_pln = amount * float(period_fx["USD"].iloc[0]) if currency == "USD" else amount
            return (initial_pln / period_fx["USD"]).rename(name)

        if calculation == "eur":
            period_fx = period_fx.dropna(subset=["EUR", "USD"])
            if period_fx.empty:
                return pd.Series(dtype=float, name=name)
            initial_usd = amount if currency == "USD" else amount / float(period_fx["USD"].iloc[0])
            usd_per_eur = period_fx["EUR"] / period_fx["USD"]
            return (initial_usd * usd_per_eur / usd_per_eur.iloc[0]).rename(name)

        close = self.closes[name].loc[(self.closes[name].index >= start) & (self.closes[name].index <= end)]
        if close.empty:
            return pd.Series(dtype=float, name=name)
        instrument_currency = self.assets_by_name[name]["currency"]
        if instrument_currency == "USD":
            initial_usd = amount if currency == "USD" else amount / float(usd_rate.loc[close.index[0]])
            return (initial_usd * close / close.iloc[0]).rename(name)

        rates = usd_rate.reindex(close.index).ffill()
        valid = close.notna() & rates.notna()
        close = close.loc[valid]
        rates = rates.loc[valid]
        if close.empty:
            return pd.Series(dtype=float, name=name)
        initial_pln = amount * float(rates.iloc[0]) if currency == "USD" else amount
        return (initial_pln * close / close.iloc[0] / rates).rename(name)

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
            if currency not in {"USD", "PLN"}:
                raise ValueError("Wybierz walutę USD albo PLN.")

            requested_assets = list(self.comparison_assets)
            self.value_series = {}
            rows = []
            for name in requested_assets:
                series = self._calculate_asset(name, start, end, amount, currency).dropna()
                if series.empty:
                    continue
                first_date, last_date = series.index[0], series.index[-1]
                first_usd = amount if currency == "USD" else amount / float(self.fx["USD"].loc[first_date])
                first_pln = first_usd * float(self.fx["USD"].loc[first_date])
                final_usd = float(series.iloc[-1])
                final_pln = final_usd * float(self.fx["USD"].loc[last_date])
                cpi_levels = self.cpi_index.reindex([first_date, last_date]).ffill()
                if cpi_levels.isna().any() or cpi_levels.iloc[0] == 0:
                    real_final_usd = float("nan")
                else:
                    real_final_usd = final_usd / float(cpi_levels.iloc[1] / cpi_levels.iloc[0])
                return_pct = (final_usd / first_usd - 1) * 100
                self.value_series[name] = series
                rows.append((name, first_date, last_date, first_pln, final_usd, final_pln, real_final_usd, return_pct))

            if not rows:
                raise ValueError("Brak danych dla wybranego zakresu dat.")
            rows.sort(key=lambda row: row[7], reverse=True)
            self._populate_table(rows)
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
        config_path = RESOURCE_DIR / "instrumenty.json"
        temporary_path = config_path.with_suffix(".json.tmp")
        temporary_path.write_text(
            json.dumps(self.instrument_config, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        temporary_path.replace(config_path)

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

    def _populate_table(self, rows: list[tuple]) -> None:
        self.table.delete(*self.table.get_children())
        for name, start_date, end_date, start_pln, end_usd, end_pln, real_usd, return_pct in rows:
            self.asset_vars.setdefault(name, True)
            self.table.insert(
                "",
                tk.END,
                values=(
                    "☑" if self.asset_vars[name] else "☐",
                    name,
                    start_date.strftime("%Y-%m"),
                    f"{start_pln:,.2f}",
                    end_date.strftime("%Y-%m"),
                    f"{end_usd:,.2f}",
                    f"{end_pln:,.2f}",
                    "—" if pd.isna(real_usd) else f"{real_usd:,.2f}",
                    f"{return_pct:+,.2f}%",
                ),
            )

    def _draw_plot(self) -> None:
        self.axes.clear()
        any_line = False
        for name, series in self.value_series.items():
            if self.asset_vars.get(name, True):
                self.axes.plot(series.index, series.values, label=name, linewidth=1.6)
                any_line = True

        self.axes.set_title("Wartość inwestycji w czasie")
        self.axes.set_xlabel("Data")
        self.axes.set_ylabel("Wartość portfela (USD)")
        self.axes.yaxis.set_major_formatter(StrMethodFormatter("${x:,.0f}"))
        self.axes.grid(True, alpha=0.25)
        if any_line:
            self.axes.legend(loc="best", fontsize="small")
        else:
            self.axes.text(0.5, 0.5, "Wybierz co najmniej jedno aktywo", ha="center", va="center", transform=self.axes.transAxes)
        self.figure.tight_layout()
        self.chart.draw_idle()

    def _on_table_click(self, event: tk.Event):
        row_id = self.table.identify_row(event.y)
        column_id = self.table.identify_column(event.x)
        if row_id and column_id.startswith("#"):
            column_index = int(column_id[1:]) - 1
            if 0 <= column_index < len(self.columns):
                self._active_cell = (row_id, self.columns[column_index])
        if row_id and column_id == "#1":
            name = self.table.set(row_id, "asset")
            self.asset_vars[name] = not self.asset_vars.get(name, True)
            self.table.set(row_id, "plot", "☑" if self.asset_vars[name] else "☐")
            self._draw_plot()
            return "break"
        return None

    def _export_table_excel(self) -> None:
        output = filedialog.asksaveasfilename(
            parent=self,
            title="Eksportuj tabelę do Excela",
            defaultextension=".xlsx",
            initialfile="porownanie_inwestycji.xlsx",
            filetypes=[("Excel Workbook", "*.xlsx")],
        )
        if not output:
            return

        export_columns = [column for column in self.columns if column != "plot"]
        numeric_styles = {
            "start_pln": 1,
            "end_usd": 1,
            "end_pln": 1,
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
        ET.SubElement(content_types, tag(content_ns, "Override"), {"PartName": "/xl/worksheets/sheet1.xml", "ContentType": "application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"})
        ET.SubElement(content_types, tag(content_ns, "Override"), {"PartName": "/xl/styles.xml", "ContentType": "application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"})

        root_rels = ET.Element(tag(package_rel_ns, "Relationships"))
        ET.SubElement(root_rels, tag(package_rel_ns, "Relationship"), {
            "Id": "rId1",
            "Type": "http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument",
            "Target": "xl/workbook.xml",
        })

        workbook = ET.Element(tag(main_ns, "workbook"))
        sheets = ET.SubElement(workbook, tag(main_ns, "sheets"))
        ET.SubElement(sheets, tag(main_ns, "sheet"), {"name": "Porównanie", "sheetId": "1", tag(office_rel_ns, "id"): "rId1"})
        workbook_rels = ET.Element(tag(package_rel_ns, "Relationships"))
        ET.SubElement(workbook_rels, tag(package_rel_ns, "Relationship"), {
            "Id": "rId1",
            "Type": "http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet",
            "Target": "worksheets/sheet1.xml",
        })
        ET.SubElement(workbook_rels, tag(package_rel_ns, "Relationship"), {
            "Id": "rId2",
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

        worksheet = ET.Element(tag(main_ns, "worksheet"))
        sheet_data = ET.SubElement(worksheet, tag(main_ns, "sheetData"))
        export_rows = [
            [self.table_headers[column] for column in export_columns],
            *[
                [self.table.set(item_id, column) for column in export_columns]
                for item_id in self.table.get_children("")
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

        try:
            with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as workbook_file:
                workbook_file.writestr("[Content_Types].xml", ET.tostring(content_types, encoding="utf-8", xml_declaration=True))
                workbook_file.writestr("_rels/.rels", ET.tostring(root_rels, encoding="utf-8", xml_declaration=True))
                workbook_file.writestr("xl/workbook.xml", ET.tostring(workbook, encoding="utf-8", xml_declaration=True))
                workbook_file.writestr("xl/_rels/workbook.xml.rels", ET.tostring(workbook_rels, encoding="utf-8", xml_declaration=True))
                workbook_file.writestr("xl/styles.xml", ET.tostring(styles, encoding="utf-8", xml_declaration=True))
                workbook_file.writestr("xl/worksheets/sheet1.xml", ET.tostring(worksheet, encoding="utf-8", xml_declaration=True))
        except Exception as error:
            messagebox.showerror("Błąd eksportu", f"Nie udało się zapisać pliku Excel:\n{error}", parent=self)
            return
        messagebox.showinfo("Eksport zakończony", f"Zapisano tabelę do pliku:\n{output}", parent=self)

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

    def _show_table_context_menu(self, event: tk.Event):
        row_id = self.table.identify_row(event.y)
        column_id = self.table.identify_column(event.x)
        if not row_id or not column_id.startswith("#"):
            return
        column_index = int(column_id[1:]) - 1
        if not 0 <= column_index < len(self.columns):
            return
        self._active_cell = (row_id, self.columns[column_index])
        self.table.selection_set(row_id)
        self.table.focus(row_id)
        self.copy_menu.tk_popup(event.x_root, event.y_root)

    def _copy_to_clipboard(self, text: str, message: str) -> None:
        self.clipboard_clear()
        self.clipboard_append(text)
        self.update_idletasks()
        self.status_var.set(message)

    def _copy_active_cell(self) -> None:
        if not self._active_cell:
            return
        row_id, column = self._active_cell
        value = self.table.set(row_id, column)
        if column == "plot":
            return
        self._copy_to_clipboard(value, f"Skopiowano komórkę: {value}")

    def _copy_active_row(self) -> None:
        if not self._active_cell:
            return
        row_id, _column = self._active_cell
        values = [self.table.set(row_id, column) for column in self.columns if column != "plot"]
        self._copy_to_clipboard("\t".join(values), "Skopiowano cały wiersz do schowka.")

    def _copy_cell_shortcut(self, _event: tk.Event):
        self._copy_active_cell()
        return "break"

    def _copy_row_shortcut(self, _event: tk.Event):
        self._copy_active_row()
        return "break"

    def _sort_column(self, column: str) -> None:
        reverse = self._sort_reverse.get(column, False)

        def key(item_id: str):
            value = self.table.set(item_id, column).strip()
            if column in {"start_pln", "end_usd", "end_pln", "real_usd", "return"}:
                return float(value.replace(",", "").replace("%", "").replace("+", "").replace("—", "nan"))
            return value.casefold()

        items = list(self.table.get_children(""))
        items.sort(key=key, reverse=reverse)
        for index, item in enumerate(items):
            self.table.move(item, "", index)
        self._sort_reverse[column] = not reverse


if __name__ == "__main__":
    InvestmentApp().mainloop()
