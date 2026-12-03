from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

import pandas as pd

import apka_inwest_gui as app_mod


class DataInitTests(unittest.TestCase):
    def _write_csv(self, directory: Path, name: str, rows: list[str]) -> dict:
        content = ("Data,Zamkniecie\n" + "\n".join(rows) + "\n").encode("utf-8")
        (directory / name).write_bytes(content)
        return {"name": name, "git_blob_sha1": app_mod.git_blob_sha1(content)}

    def test_non_frozen_returns_resource_dir(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            res = Path(tmp) / "Dane"
            res.mkdir()
            result = app_mod.initialize_writable_data_dir(
                resource_dir=res,
                local_dir=Path(tmp) / "Local",
                app_version="0.20",
                is_frozen=False,
            )
            self.assertEqual(result, res)

    def test_frozen_upgrade_merges_assets_and_preserves_user_selection(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bundle = root / "bundle"
            local = root / "local"
            bundle.mkdir()
            local.mkdir()

            # Initial local installation (v0.19) with newer fx_m.csv than bundle.
            local_fx = self._write_csv(local, "fx_m.csv", ["2025-12-31,3.60", "2026-02-28,3.70"])
            local_nvda = self._write_csv(local, "nvda_us_m.csv", ["2025-12-31,100.0"])
            local_manifest = {
                "schema_version": 1,
                "files": [local_fx, local_nvda],
                "assets": [
                    {"id": "nvda", "name": "NVIDIA", "calculation": "price", "file": "nvda_us_m.csv", "currency": "USD"},
                ],
                "comparison_assets": ["NVIDIA"],
            }
            (local / "instrumenty.json").write_text(json.dumps(local_manifest), encoding="utf-8")
            (local / ".bundled_version").write_text("0.19\n", encoding="utf-8")

            # Upgraded bundle (v0.20) with older fx_m.csv, newer nvda_us_m.csv, and a new asset.
            bundle_fx = self._write_csv(bundle, "fx_m.csv", ["2025-12-31,3.60"])
            bundle_nvda = self._write_csv(bundle, "nvda_us_m.csv", ["2025-12-31,100.0", "2026-01-31,110.0"])
            bundle_aapl = self._write_csv(bundle, "aapl_us_m.csv", ["2025-12-31,200.0"])
            bundle_manifest = {
                "schema_version": 1,
                "files": [bundle_fx, bundle_nvda, bundle_aapl],
                "assets": [
                    {"id": "nvda", "name": "NVIDIA", "calculation": "price", "file": "nvda_us_m.csv", "currency": "USD"},
                    {"id": "aapl", "name": "Apple", "calculation": "price", "file": "aapl_us_m.csv", "currency": "USD"},
                ],
                "comparison_assets": ["NVIDIA", "Apple"],
            }
            (bundle / "instrumenty.json").write_text(json.dumps(bundle_manifest), encoding="utf-8")

            result = app_mod.initialize_writable_data_dir(
                resource_dir=bundle,
                local_dir=local,
                app_version="0.20",
                is_frozen=True,
            )
            self.assertEqual(result, local)
            self.assertEqual((local / ".bundled_version").read_text(encoding="utf-8").strip(), "0.20")
            self.assertTrue((local / "aapl_us_m.csv").is_file())
            # Newer local fx_m.csv must not be downgraded by older bundle file.
            self.assertIn("2026-02-28", (local / "fx_m.csv").read_text(encoding="utf-8"))
            # Newer bundle nvda_us_m.csv should update older local file.
            self.assertIn("2026-01-31", (local / "nvda_us_m.csv").read_text(encoding="utf-8"))

            merged = app_mod.load_instrument_config(local)
            self.assertEqual([a["id"] for a in merged["assets"]], ["nvda", "aapl"])
            self.assertEqual(merged["comparison_assets"], ["NVIDIA"])


class CalculationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.dates = pd.to_datetime(["2025-01-31", "2025-02-28", "2025-03-31"])
        self.fx = pd.DataFrame(
            {"EUR": [4.0, 4.2, 4.4], "USD": [4.0, 3.5, 4.0]},
            index=self.dates,
        )
        # CPI ends one month earlier than fx to verify asof fallback.
        self.cpi_indices = {
            "USD": pd.Series([1.0, 1.05], index=self.dates[:2]),
            "PLN": pd.Series([1.0, 1.10], index=self.dates[:2]),
            "EUR": pd.Series(dtype=float),
        }

    def test_cash_pln_and_eur_summaries_across_target_currencies(self) -> None:
        asset_pln = {"id": "cash_pln", "name": "Gotówka PLN", "calculation": "cash_pln"}
        series_pln = app_mod.compute_asset_series(
            name="Gotówka PLN",
            asset=asset_pln,
            close_series=None,
            fx=self.fx,
            start=self.dates[0],
            end=self.dates[2],
            amount=1000.0,
            currency="PLN",
        )
        row_pln = app_mod.summarize_asset(
            name="Gotówka PLN",
            series=series_pln,
            fx=self.fx,
            cpi_indices=self.cpi_indices,
            amount=1000.0,
            input_currency="PLN",
            target_currency="PLN",
        )
        self.assertIsNotNone(row_pln)
        _name, _first, _last, start_val, end_val, real_val, return_pct = row_pln
        self.assertAlmostEqual(start_val, 1000.0)
        self.assertAlmostEqual(end_val, 1000.0)
        self.assertAlmostEqual(real_val, 1000.0 / 1.10)
        self.assertAlmostEqual(return_pct, 0.0)

        row_usd = app_mod.summarize_asset(
            name="Gotówka PLN",
            series=series_pln,
            fx=self.fx,
            cpi_indices=self.cpi_indices,
            amount=1000.0,
            input_currency="PLN",
            target_currency="USD",
        )
        self.assertIsNotNone(row_usd)
        self.assertAlmostEqual(row_usd[3], 250.0)
        self.assertAlmostEqual(row_usd[4], 250.0)
        self.assertAlmostEqual(row_usd[5], 250.0 / 1.05)
        self.assertAlmostEqual(row_usd[6], 0.0)

        eur_asset = {"id": "eur", "name": "EUR (waluta)", "calculation": "eur"}
        series_eur = app_mod.compute_asset_series(
            name="EUR (waluta)",
            asset=eur_asset,
            close_series=None,
            fx=self.fx,
            start=self.dates[0],
            end=self.dates[2],
            amount=500.0,
            currency="EUR",
        )
        row_eur = app_mod.summarize_asset(
            name="EUR (waluta)",
            series=series_eur,
            fx=self.fx,
            cpi_indices=self.cpi_indices,
            amount=500.0,
            input_currency="EUR",
            target_currency="EUR",
        )
        self.assertIsNotNone(row_eur)
        self.assertAlmostEqual(row_eur[3], 500.0)
        self.assertAlmostEqual(row_eur[4], 500.0)
        self.assertTrue(pd.isna(row_eur[5]))
        self.assertAlmostEqual(row_eur[6], 0.0)

        converted_pln = app_mod.convert_series_currency(series_eur, self.fx, "PLN")
        converted_eur = app_mod.convert_series_currency(series_eur, self.fx, "EUR")
        self.assertAlmostEqual(float(converted_pln.iloc[-1]), 2200.0)
        self.assertAlmostEqual(float(converted_eur.iloc[-1]), 500.0)

    def test_locales_pl_and_en_have_matching_keys(self) -> None:
        locales = app_mod.discover_locales()
        self.assertIn("pl", locales)
        self.assertIn("en", locales)
        pl_keys = set(locales["pl"]["strings"])
        en_keys = set(locales["en"]["strings"])
        self.assertEqual(pl_keys, en_keys)
        self.assertEqual(len(locales["en"]["months"]), 12)

    def test_eur_conversion_and_missing_fx_month_safety(self) -> None:
        # Remove middle FX month to ensure asof/align handles gaps cleanly.
        sparse_fx = self.fx.iloc[[0, 2]]
        eur_asset = {"id": "eur", "name": "EUR (waluta)", "calculation": "eur"}
        eur_series = app_mod.compute_asset_series(
            name="EUR (waluta)",
            asset=eur_asset,
            close_series=None,
            fx=sparse_fx,
            start=self.dates[0],
            end=self.dates[2],
            amount=1000.0,
            currency="USD",
        )
        # Start USD/EUR = 4.0/4.0 = 1.0; End USD/EUR = 4.4/4.0 = 1.1 -> 1100 USD
        self.assertAlmostEqual(float(eur_series.iloc[-1]), 1100.0)

        us_asset = {"id": "nvda", "name": "NVIDIA", "calculation": "price", "currency": "USD"}
        close = pd.Series([100.0, 120.0, 150.0], index=self.dates)
        # Start on missing middle FX month when investing in PLN: must use asof rate (4.0) without KeyError.
        us_series = app_mod.compute_asset_series(
            name="NVIDIA",
            asset=us_asset,
            close_series=close,
            fx=sparse_fx,
            start=self.dates[1],
            end=self.dates[2],
            amount=400.0,
            currency="PLN",
        )
        self.assertAlmostEqual(float(us_series.iloc[0]), 100.0)
        self.assertAlmostEqual(float(us_series.iloc[-1]), 125.0)


class DiscoveryTests(unittest.TestCase):
    def test_discover_local_instruments_registers_price_csvs_only(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp)
            (data_dir / "cdr_m.csv").write_text(
                "Data,Otwarcie,Najwyzszy,Najnizszy,Zamkniecie,Wolumen\n2025-01-31,100,110,95,105,12345\n",
                encoding="utf-8",
            )
            (data_dir / "tsla_us_m.csv").write_text(
                "Data,Otwarcie,Najwyzszy,Najnizszy,Zamkniecie,Wolumen\n2025-01-31,200,210,190,205,99999\n",
                encoding="utf-8",
            )
            # Non-instrument CSVs must be ignored.
            (data_dir / "10yply_b_m.csv").write_text(
                "Data,Otwarcie,Najwyzszy,Najnizszy,Zamkniecie\n2025-01-31,5.8,5.9,5.7,5.85\n",
                encoding="utf-8",
            )
            (data_dir / "cpiypl_m_m.csv").write_text(
                "Data,Otwarcie,Najwyzszy,Najnizszy,Zamkniecie\n2025-01-31,4.9,4.9,4.9,4.9\n",
                encoding="utf-8",
            )

            config = {"schema_version": 1, "files": [], "assets": [], "comparison_assets": []}
            added = app_mod.discover_local_instruments(data_dir, config)
            app_mod.validate_instrument_config(config)

            self.assertEqual([a["file"] for a in added], ["cdr_m.csv", "tsla_us_m.csv"])
            self.assertEqual(added[0]["name"], "CD Projekt (CDR)")
            self.assertEqual(added[0]["currency"], "PLN")
            self.assertEqual(added[1]["name"], "TSLA")
            self.assertEqual(added[1]["currency"], "USD")
            # Newly discovered instruments must be available to add, not auto-added to comparison.
            self.assertEqual(config["comparison_assets"], [])

    def test_discover_remote_csv_instruments(self) -> None:
        manifest = {"schema_version": 1, "files": [], "assets": []}
        listing = [
            {"type": "file", "name": "ale_m.csv", "sha": "a" * 40},
            {"type": "file", "name": "10yusy_b_m.csv", "sha": "b" * 40},
            {"type": "file", "name": "cpiypl_m_m.csv", "sha": "c" * 40},
            {"type": "file", "name": "wig20_m.csv", "sha": "d" * 40},
        ]

        def fake_fetcher(url: str, timeout: float = 10.0, method: str = "GET", headers=None) -> bytes:
            if url == app_mod.REMOTE_CONTENTS_API:
                return json.dumps(listing).encode("utf-8")
            if url.endswith("/ale_m.csv") or url.endswith("/wig20_m.csv"):
                return b"Data,Otwarcie,Najwyzszy,Najnizszy,Zamkniecie,Wolumen\n2025-01-31,1,1,1,1,100\n"
            return b"Data,Otwarcie,Najwyzszy,Najnizszy,Zamkniecie\n2025-01-31,1,1,1,1\n"

        assets, files = app_mod.discover_remote_csv_instruments(manifest, fetcher=fake_fetcher)
        self.assertEqual([a["id"] for a in assets], ["ale", "wig20"])
        self.assertEqual([f["name"] for f in files], ["ale_m.csv", "wig20_m.csv"])


class AssetCategorizationTests(unittest.TestCase):
    def test_asset_currency_and_category_normalization(self) -> None:
        self.assertEqual(app_mod.asset_currency({"id": "eur", "calculation": "eur"}), "EUR")
        self.assertEqual(app_mod.asset_currency({"id": "cash_usd", "calculation": "cash_usd"}), "USD")
        self.assertEqual(app_mod.asset_currency({"id": "cash_pln", "calculation": "cash_pln"}), "PLN")
        self.assertEqual(app_mod.asset_currency({"id": "edo", "calculation": "edo"}), "PLN")
        self.assertEqual(app_mod.asset_currency({"id": "11b", "calculation": "price", "currency": "PLN"}), "PLN")
        self.assertEqual(app_mod.asset_currency({"id": "nvda", "calculation": "price", "currency": "USD"}), "USD")

        self.assertEqual(
            app_mod.asset_category({"id": "wig20", "type": "Indeksy", "calculation": "price", "currency": "PLN"}),
            "Indeksy WIG",
        )
        self.assertEqual(
            app_mod.asset_category({"id": "11b", "type": "Akcje", "calculation": "price", "currency": "PLN"}),
            "Akcje GPW",
        )
        self.assertEqual(
            app_mod.asset_category({"id": "nvda", "type": "Akcje", "calculation": "price", "currency": "USD"}),
            "Akcje USA",
        )
        self.assertEqual(
            app_mod.asset_category({"id": "edo", "type": "Obligacje", "calculation": "edo"}),
            "Obligacje",
        )

    def test_project_manifest_valid_and_no_cpi_assets(self) -> None:
        manifest_path = Path(__file__).resolve().parent / "Dane" / "instrumenty.json"
        config = json.loads(manifest_path.read_text(encoding="utf-8"))
        app_mod.validate_instrument_config(config)
        calcs = {a.get("calculation") for a in config["assets"]}
        self.assertNotIn("cpi_pl", calcs)
        self.assertNotIn("cpi_us", calcs)
        types = {app_mod.asset_category(a) for a in config["assets"]}
        self.assertIn("Akcje GPW", types)
        self.assertIn("Akcje USA", types)
        file_names = {f["name"] for f in config["files"]}
        self.assertIn("cpiyeu_m_m.csv", file_names)
        self.assertIn("sxrq_de_m.csv", file_names)

    def test_eur_price_asset_calculation_and_de_inference(self) -> None:
        dates = pd.to_datetime(["2025-01-31", "2025-02-28", "2025-03-31"])
        fx = pd.DataFrame({"EUR": [4.0, 4.2, 4.4], "USD": [4.0, 3.5, 4.0]}, index=dates)
        close = pd.Series([100.0, 110.0, 120.0], index=dates)
        eur_bond = {
            "id": "sxrq",
            "name": "EUR Obligacje(SXRQ*)",
            "type": "Obligacje",
            "calculation": "price",
            "file": "sxrq_de_m.csv",
            "currency": "EUR",
        }
        # Start with 1000 EUR -> grows +20% to 1200 EUR -> at end EUR/USD = 4.4/4.0 = 1.1 -> 1320 USD
        series_usd = app_mod.compute_asset_series(
            name="EUR Obligacje(SXRQ*)",
            asset=eur_bond,
            close_series=close,
            fx=fx,
            start=dates[0],
            end=dates[2],
            amount=1000.0,
            currency="EUR",
        )
        self.assertAlmostEqual(float(series_usd.iloc[0]), 1000.0)
        self.assertAlmostEqual(float(series_usd.iloc[-1]), 1320.0)

        cpi_indices = {
            "USD": pd.Series([1.0, 1.0, 1.0], index=dates),
            "PLN": pd.Series([1.0, 1.0, 1.0], index=dates),
            "EUR": pd.Series([1.0, 1.02, 1.05], index=dates),
        }
        row_eur = app_mod.summarize_asset(
            name="EUR Obligacje(SXRQ*)",
            series=series_usd,
            fx=fx,
            cpi_indices=cpi_indices,
            amount=1000.0,
            input_currency="EUR",
            target_currency="EUR",
        )
        self.assertIsNotNone(row_eur)
        self.assertAlmostEqual(row_eur[3], 1000.0)
        self.assertAlmostEqual(row_eur[4], 1200.0)
        self.assertAlmostEqual(row_eur[5], 1200.0 / 1.05)
        self.assertAlmostEqual(row_eur[6], 20.0)

        inferred_known = app_mod.infer_asset_from_filename("sxrq_de_m.csv", set(), set())
        self.assertEqual(inferred_known["currency"], "EUR")
        self.assertEqual(inferred_known["type"], "Obligacje")

        inferred_generic = app_mod.infer_asset_from_filename("dax_de_m.csv", set(), set())
        self.assertEqual(inferred_generic["id"], "dax")
        self.assertEqual(inferred_generic["currency"], "EUR")


if __name__ == "__main__":
    unittest.main()
