import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from megatron_xmr2.p2pool import snapshot


class PoolTelemetryTest(unittest.TestCase):
    @patch("megatron_xmr2.p2pool.request", return_value={"status":"OK","synchronized":True,"height":123})
    def test_absent_live_zero_and_stale(self, _):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(snapshot(tmp)["stats"], {})
            path = Path(tmp)/"local"/"stratum"
            path.parent.mkdir()
            path.write_text(json.dumps({"connections": 0, "hashrate_15m": 0, "shares_found": 2, "wallet":"private"}))
            result = snapshot(tmp)
            self.assertEqual(result["stats"], {"connections":0,"hashrate_15m":0,"shares_found":2})
            self.assertIn("Synced", result["node"])
            os.utime(path, (1,1))
            self.assertEqual(snapshot(tmp)["stats"], {})
