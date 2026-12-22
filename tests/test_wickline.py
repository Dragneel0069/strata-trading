"""Read-only Wickline handoff and offline source distribution."""

import io
import unittest
from dataclasses import replace
from zipfile import ZipFile

import app
from core.engine import Bar, Settings
from core.nifty_data import options_init


class WicklineTests(unittest.TestCase):
    def setUp(self):
        self.workspace = app.Session()

    def test_option_run_preserves_index_prices_and_option_fills(self):
        cfg = Settings(**options_init()["defaults"])
        rows, name = app.load(cfg, self.workspace)
        app.save_run(self.workspace, cfg, rows, name)
        key = next(iter(self.workspace.runs))
        original = self.workspace.rows
        data = app.wickline_run(key, self.workspace)
        self.assertEqual(data["interval"], "5m")
        self.assertEqual(data["offset"], 19800)
        self.assertEqual(len(data["bars"]), 75)
        self.assertEqual(data["bars"][0], [rows[0].t, rows[0].opening, rows[0].high,
                                          rows[0].low, rows[0].close, None])
        self.assertEqual(data["fills"][0]["side"], "Buy")
        self.assertIn(data["fills"][0]["right"], ("CE", "PE"))
        self.assertIs(self.workspace.rows, original)
        with self.assertRaisesRegex(ValueError, "expired"):
            app.wickline_run(key, app.Session())

    def test_reject_ticks_and_missing_index_prices(self):
        cfg = Settings(**options_init()["defaults"])
        rows, name = app.load(cfg, self.workspace)
        self.workspace.runs["ticks"] = (cfg.model_copy(update={"interval": "tick"}), rows, name)
        with self.assertRaisesRegex(ValueError, "time-based"):
            app.wickline_run("ticks", self.workspace)
        incomplete = [replace(rows[0], opening=None), *rows[1:]]
        self.workspace.runs["incomplete"] = (cfg, incomplete, name)
        with self.assertRaisesRegex(ValueError, "index_open"):
            app.wickline_run("incomplete", self.workspace)

    def test_cash_volume_and_import_are_preserved(self):
        cfg = Settings(source="csv")
        rows = [Bar(f"2025-01-{i:02}", i, i+1, i, i+1, i*100) for i in range(1, 26)]
        app.save_run(self.workspace, cfg, rows, "CSV")
        key = next(iter(self.workspace.runs))
        data = app.wickline_run(key, self.workspace)
        self.assertEqual(data["bars"][0][-1], 100)
        self.assertEqual(data["offset"], 0)
        self.assertEqual(self.workspace.rows, [])

    def test_download_bundles_browser_and_notices(self):
        with ZipFile(io.BytesIO(app.download().body)) as archive:
            for name in ("index.html", "js/strata.js", "js/lang/en.js", "css/style.css",
                         "vendor/lightweight-charts.mjs", "vendor/LICENSE-lightweight-charts.txt"):
                self.assertIn("Strata/vendor/wickline/" + name, archive.namelist())
            self.assertIn("Strata/LICENSES/Wickline.txt", archive.namelist())
            self.assertIn("Strata/LICENSES/Wickline-source.txt", archive.namelist())
            for path in (app.ROOT / "vendor/wickline").rglob("*"):
                if path.is_file():
                    self.assertIn("Strata/" + path.relative_to(app.ROOT).as_posix(), archive.namelist())
