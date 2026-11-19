from __future__ import annotations

import csv
import sys
import tkinter as tk
from pathlib import Path
from tkinter import ttk

from PIL import Image, ImageTk


APP_DIR = Path(__file__).resolve().parent
RESOURCE_DIR = Path(getattr(sys, "_MEIPASS", APP_DIR))
SUMMARY_FILE = RESOURCE_DIR / "podsumowanie_inwestycji_1000_usd.csv"
CHART_FILE = RESOURCE_DIR / "wartosc_inwestycji_1000_usd.png"
VERSION_FILE = RESOURCE_DIR / "VERSION"
APP_VERSION = VERSION_FILE.read_text(encoding="utf-8").strip() if VERSION_FILE.exists() else "0.1"


class InvestmentApp(tk.Tk):
    def __init__(self) -> None:
        super().__init__()
        self.title(f"WinInwest {APP_VERSION} — Inwestycje - Stopa zwrotu")
        self.geometry("1500x850")
        self.minsize(950, 600)
        self.configure(bg="#f3f5f8")

        self._source_image = Image.open(CHART_FILE)
        self._photo = None
        self._sort_reverse: dict[str, bool] = {}
        self._build_ui()
        self._load_table()

    def _build_ui(self) -> None:
        style = ttk.Style(self)
        style.theme_use("clam")
        style.configure("Treeview", rowheight=28, font=("Segoe UI", 9))
        style.configure("Treeview.Heading", font=("Segoe UI", 9, "bold"))
        style.configure("TLabel", background="#f3f5f8", font=("Segoe UI", 10))

        title = ttk.Label(
            self,
            text="Wartość inwestycji 1000 USD",
            font=("Segoe UI", 18, "bold"),
        )
        title.pack(anchor="w", padx=18, pady=(14, 3))
        subtitle = ttk.Label(
            self,
            text="Tabela wyników i wykres wartości w USD — wartości końcowe posortowane według nominalnej stopy zwrotu",
        )
        subtitle.pack(anchor="w", padx=18, pady=(0, 12))

        panes = ttk.Panedwindow(self, orient=tk.HORIZONTAL)
        panes.pack(fill=tk.BOTH, expand=True, padx=14, pady=(0, 12))

        table_frame = ttk.Frame(panes, padding=6)
        chart_frame = ttk.Frame(panes, padding=6)
        panes.add(table_frame, weight=5)
        panes.add(chart_frame, weight=6)

        columns = ("instrument", "start", "pln_start", "usd_end", "pln_end", "real_usd", "return")
        self.table = ttk.Treeview(table_frame, columns=columns, show="headings")
        headings = {
            "instrument": "Instrument",
            "start": "Początek",
            "pln_start": "Start (PLN)",
            "usd_end": "Koniec (USD)",
            "pln_end": "Koniec (PLN)",
            "real_usd": "USD realnie*",
            "return": "Zwrot",
        }
        widths = {
            "instrument": 175,
            "start": 78,
            "pln_start": 105,
            "usd_end": 115,
            "pln_end": 115,
            "real_usd": 115,
            "return": 105,
        }
        for column in columns:
            self.table.heading(
                column,
                text=headings[column],
                command=lambda selected=column: self._sort_column(selected),
            )
            self.table.column(column, width=widths[column], minwidth=72, anchor="w" if column == "instrument" else "e")

        y_scroll = ttk.Scrollbar(table_frame, orient=tk.VERTICAL, command=self.table.yview)
        x_scroll = ttk.Scrollbar(table_frame, orient=tk.HORIZONTAL, command=self.table.xview)
        self.table.configure(yscrollcommand=y_scroll.set, xscrollcommand=x_scroll.set)
        self.table.grid(row=0, column=0, sticky="nsew")
        y_scroll.grid(row=0, column=1, sticky="ns")
        x_scroll.grid(row=1, column=0, sticky="ew")
        table_frame.rowconfigure(0, weight=1)
        table_frame.columnconfigure(0, weight=1)

        self.chart_canvas = tk.Canvas(chart_frame, background="white", highlightthickness=0)
        self.chart_canvas.pack(fill=tk.BOTH, expand=True)
        self.chart_canvas.bind("<Configure>", self._resize_chart)

        note = ttk.Label(
            self,
            text="* Korekta inflacyjna jest szacunkowa (na podstawie rocznych wskaźników CPI). IEF i ETF B-TBSP nie uwzględniają wypłat.",
            wraplength=1450,
        )
        note.pack(anchor="w", padx=18, pady=(0, 12))

    def _load_table(self) -> None:
        with SUMMARY_FILE.open("r", encoding="utf-8-sig", newline="") as file:
            for row in csv.DictReader(file):
                self.table.insert(
                    "",
                    tk.END,
                    values=(
                        row["Instrument"],
                        row["Data początku"],
                        self._money(row["Wartość początkowa (PLN)"]),
                        self._money(row["Wartość końcowa (USD)"]),
                        self._money(row["Wartość końcowa (PLN)"]),
                        self._money(row["Wartość końcowa USD po korekcie inflacji"]),
                        f"{float(row['Stopa zwrotu nominalna (%)']):+,.2f}%",
                    ),
                )

    @staticmethod
    def _money(value: str) -> str:
        return f"{float(value):,.2f}"

    def _sort_column(self, column: str) -> None:
        reverse = self._sort_reverse.get(column, False)

        def sort_key(item_id: str):
            value = self.table.set(item_id, column).strip()
            if column in {"pln_start", "usd_end", "pln_end", "real_usd", "return"}:
                return float(value.replace(",", "").replace("%", "").replace("+", ""))
            return value.casefold()

        items = list(self.table.get_children(""))
        items.sort(key=sort_key, reverse=reverse)
        for index, item_id in enumerate(items):
            self.table.move(item_id, "", index)
        self._sort_reverse[column] = not reverse

    def _resize_chart(self, event: tk.Event) -> None:
        if event.width < 10 or event.height < 10:
            return
        image = self._source_image.copy()
        image.thumbnail((event.width - 12, event.height - 12), Image.Resampling.LANCZOS)
        self._photo = ImageTk.PhotoImage(image)
        self.chart_canvas.delete("all")
        self.chart_canvas.create_image(event.width // 2, event.height // 2, image=self._photo, anchor=tk.CENTER)


if __name__ == "__main__":
    InvestmentApp().mainloop()
