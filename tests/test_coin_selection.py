import json
import tempfile
import unittest
from pathlib import Path

from megatron_xmr2.coin_manager import CoinSelection


class CoinSelectionTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "prefs" / "coins.json"

    def test_default_and_persistence(self):
        selection = CoinSelection(self.path)
        self.assertEqual(selection.selected, "XMR")
        self.assertFalse(self.path.exists())
        selection.select("ZEPH")
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(CoinSelection(self.path).selected, "ZEPH")
        self.assertTrue(selection.public_state()["coins"][1]["telemetry_available"])

    def test_existing_metadata_and_unknown_coin(self):
        self.path.parent.mkdir()
        self.path.write_text('{"future_setting": true}')
        selection = CoinSelection(self.path)
        with self.assertRaises(ValueError):
            selection.select("INVALID")
        self.assertEqual(json.loads(self.path.read_text()), {"future_setting": True})
        selection.select("ZEPH")
        self.assertEqual(json.loads(self.path.read_text()),
                         {"future_setting": True, "selected_coin": "ZEPH"})

    def test_zephyr_profile_remains_independent_of_selected_coin(self):
        selection = CoinSelection(self.path)
        selection.save_zephyr_profile(8, False, 140.5)
        selection.select("ZEPH")
        reopened = CoinSelection(self.path)
        self.assertEqual(reopened.selected, "ZEPH")
        self.assertEqual(reopened.zephyr_profile(), {"threads": 8, "huge_pages": False, "watts": 140.5})

    def test_wownero_view_and_profile_do_not_replace_zephyr_settings(self):
        selection = CoinSelection(self.path)
        selection.save_zephyr_profile(8, False, 140)
        selection.save_wownero_profile(12, 150.5, "/opt/wownero", "/var/lib/wownero")
        selection.select("WOW")
        reopened = CoinSelection(self.path)
        self.assertEqual(reopened.selected, "WOW")
        self.assertEqual(reopened.wownero_profile(), {"threads": 12, "watts": 150.5,
                         "software_dir": "/opt/wownero", "data_dir": "/var/lib/wownero"})
        self.assertEqual(reopened.zephyr_profile()["threads"], 8)
        wownero = next(item for item in reopened.public_state()["coins"] if item["ticker"] == "WOW")
        self.assertTrue(wownero["telemetry_available"])
        self.assertIn("rx/wow", wownero["algorithm"])
        with self.assertRaises(ValueError):
            reopened.save_wownero_profile(12, 150.5, "relative", "")

    def test_corrupt_preferences_untouched_on_error(self):
        self.path.parent.mkdir()
        self.path.write_text("{ invalid")
        selection = CoinSelection(self.path)
        self.assertEqual(selection.selected, "XMR")
        self.assertTrue(selection.error)
        with self.assertRaises(ValueError):
            selection.select("ZEPH")
        self.assertEqual(self.path.read_text(), "{ invalid")


if __name__ == "__main__":
    unittest.main()
