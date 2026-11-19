from __future__ import annotations

import csv
import sys
import tkinter as tk
from pathlib import Path
from tkinter import messagebox, ttk

import pandas as pd
from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg
from matplotlib.figure import Figure
from matplotlib.ticker import StrMethodFormatter

APP_DIR = Path(__file__).resolve().parent
RESOURCE_DIR = Path(getattr(sys, "_MEIPASS", APP_DIR))
VERSION_FILE = RESOURCE_DIR / "VERSION"
APP_VERSION = VERSION_FILE.read_text(encoding="utf-8").strip() if VERSION_FILE.exists() else "0.1"
INITIAL_USD = 1000.0

STOCK_FILES = {
    "11 bit studios": ("11b_m.csv", "PLN"),
    "Oracle": ("orcl_us_m.csv", "USD"),
    "Microsoft": ("msft_us_m.csv", "USD"),
    "ETF B-TBSP (bez wypłat)": ("etfbtbsp_pl_m.csv", "PLN"),
    "IEF (bez wypłat)": ("ief_us_m1.csv", "USD"),
    "Alphabet (GOOGL)": ("googl_us_m.csv", "USD"),
    "Meta": ("meta_us_m.csv", "USD"),
    "NVIDIA": ("nvda_us_m.csv", "USD"),
    "Broadcom": ("avgo_us_m.csv", "USD"),
    "Amazon": ("amzn_us_m.csv", "USD"),
    "Apple": ("aapl_us_m.csv", "USD"),
    "TSMC": ("tsm_us_m.csv", "USD"),
}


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


class InvestmentApp(tk.Tk):
    def __init__(self) -> None:
        super().__init__()
        self.title(f"WinInwest {APP_VERSION} — Inwestycje - Stopa zwrotu")
        self.geometry("1550x920")
        self.minsize(1050, 700)
        self.configure(bg="#f3f5f8")

        self.fx = load_monthly_csv("fx_m.csv", ["EUR", "USD"])
        self.fx = self.fx.dropna(subset=["EUR", "USD"])
        cpi_frame = load_monthly_csv("cpiyus_m_m.csv", ["Zamkniecie"])
        cpi = cpi_frame["Zamkniecie"].dropna()
        cpi = cpi[cpi > -100]
        self.cpi_index = ((1 + cpi / 100) ** (1 / 12)).cumprod()
        self.closes = {name: monthly_close(filename) for name, (filename, _) in STOCK_FILES.items()}

        # Preserve the previous analysis's common starting point and latest
        # exchange-rate date as the initial date range.
        self.default_start = pd.Timestamp("2005-02-28")
        self.default_end = self.fx.index.max()
        self.value_series: dict[str, pd.Series] = {}
        self.asset_vars: dict[str, bool] = {}
        self.asset_options = list(STOCK_FILES) + ["EUR (waluta)", "Gotówka USD"]
        self.comparison_assets = list(self.asset_options)
        self._sort_reverse: dict[str, bool] = {}
        self._build_menu()
        self._build_ui()
        self._update_analysis(show_errors=False)

    def _build_menu(self) -> None:
        menu_bar = tk.Menu(self)
        file_menu = tk.Menu(menu_bar, tearoff=False)
        file_menu.add_command(label="Zakończ", command=self.destroy, accelerator="Alt+F4")
        menu_bar.add_cascade(label="Plik", menu=file_menu)
        self.config(menu=menu_bar)
        self.bind("<Escape>", lambda _event: self.destroy())

    def _build_ui(self) -> None:
        style = ttk.Style(self)
        style.theme_use("clam")
        style.configure("Treeview", rowheight=27, font=("Segoe UI", 9))
        style.configure("Treeview.Heading", font=("Segoe UI", 9, "bold"))
        style.configure("TLabel", background="#f3f5f8", font=("Segoe UI", 9))
        style.configure("Controls.TFrame", background="#f3f5f8")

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

        panes = ttk.Panedwindow(self, orient=tk.HORIZONTAL)
        panes.pack(fill=tk.BOTH, expand=True, padx=12, pady=(0, 6))
        table_frame = ttk.Frame(panes, padding=4)
        chart_frame = ttk.Frame(panes, padding=4)
        panes.add(table_frame, weight=5)
        panes.add(chart_frame, weight=6)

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
        widths = {"plot": 58, "asset": 175, "start": 78, "start_pln": 105, "end_date": 78, "end_usd": 115, "end_pln": 115, "real_usd": 115, "return": 100}
        for column in self.columns:
            self.table.heading(
                column,
                text=headers[column],
                command=lambda selected=column: self._sort_column(selected),
            )
            self.table.column(column, width=widths[column], minwidth=45 if column == "plot" else 70, anchor="center" if column == "plot" else ("w" if column == "asset" else "e"))
        self.table.bind("<Button-1>", self._on_table_click)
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
            text="* Korekta inflacyjna jest szacunkowa (CPI z pliku to roczne wskaźniki). IEF i ETF B-TBSP nie uwzględniają wypłat.",
            wraplength=1500,
        ).pack(anchor="w", padx=16, pady=(0, 8))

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

        if name == "Gotówka USD":
            if period_fx.empty:
                return pd.Series(dtype=float, name=name)
            initial_usd = amount if currency == "USD" else amount / float(period_fx["USD"].iloc[0])
            return pd.Series(initial_usd, index=period_fx.index, name=name)

        if name == "EUR (waluta)":
            period_fx = period_fx.dropna(subset=["EUR", "USD"])
            if period_fx.empty:
                return pd.Series(dtype=float, name=name)
            initial_usd = amount if currency == "USD" else amount / float(period_fx["USD"].iloc[0])
            usd_per_eur = period_fx["EUR"] / period_fx["USD"]
            return (initial_usd * usd_per_eur / usd_per_eur.iloc[0]).rename(name)

        close = self.closes[name].loc[(self.closes[name].index >= start) & (self.closes[name].index <= end)]
        if close.empty:
            return pd.Series(dtype=float, name=name)
        instrument_currency = STOCK_FILES[name][1]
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

    def _add_asset(self) -> None:
        name = self.asset_choice_var.get()
        if not name:
            return
        if name in self.comparison_assets:
            self.status_var.set(f"{name} jest już w porównaniu.")
            return
        self.comparison_assets.append(name)
        self.asset_vars.setdefault(name, True)
        self._update_analysis()

    def _remove_asset(self) -> None:
        name = self.asset_choice_var.get()
        if not name or name not in self.comparison_assets:
            self.status_var.set("Wybierz aktywo znajdujące się w porównaniu.")
            return
        self.comparison_assets.remove(name)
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
        column = self.table.identify_column(event.x)
        if row_id and column == "#1":
            name = self.table.set(row_id, "asset")
            self.asset_vars[name] = not self.asset_vars.get(name, True)
            self.table.set(row_id, "plot", "☑" if self.asset_vars[name] else "☐")
            self._draw_plot()
            return "break"
        return None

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
