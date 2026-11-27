import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from megatron_xmr2 import wownero_lan, wownero_miner


class WowneroMinerTest(unittest.TestCase):
    def test_config_uses_only_local_daemon_and_disables_persistence(self):
        config = wownero_miner.get_config("fixture-address", "fixture-key", 3)
        self.assertFalse(config["autosave"])
        self.assertFalse(config["watch"])
        self.assertEqual(config["http"]["host"], "127.0.0.1")
        self.assertEqual(config["cpu"]["rx/wow"], [-1] * 3)
        self.assertEqual(len(config["pools"]), 1)
        pool = config["pools"][0]
        self.assertEqual(pool["url"], "127.0.0.1:34568")
        self.assertEqual(pool["algo"], "rx/wow")
        self.assertTrue(pool["daemon"])

    @patch.object(wownero_miner, "action_lock")
    @patch.object(wownero_miner, "wallet_signing_config")
    @patch.object(wownero_miner, "info", return_value={"height": 100, "synchronized": False})
    def test_unsynced_node_blocks_before_wallet_unlock(self, _info, signer, _lock):
        with self.assertRaisesRegex(RuntimeError, "finish synchronizing"):
            wownero_miner.WowMiner().start(None, "", "", 1)
        signer.assert_not_called()

    @patch.object(wownero_miner, "action_lock")
    @patch.object(wownero_miner, "wallet_signing_config")
    @patch.object(wownero_miner, "zephyr_active", return_value=True)
    @patch.object(wownero_miner, "info", return_value={"height": 100, "synchronized": True})
    def test_active_zephyr_blocks_before_wallet_unlock(self, _info, _zephyr, signer, _lock):
        with self.assertRaisesRegex(RuntimeError, "Stop the local Monero or Zephyr miner"):
            wownero_miner.WowMiner().start(None, "", "", 1)
        signer.assert_not_called()

    def test_wow_history_keeps_verified_samples_and_gaps(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "wow.sqlite"
            history = wownero_miner.hashrate_history
            history(path, 9000, 120)
            history(path, None, 180)
            rows, summary = history(path, 12000, 300)
            self.assertEqual(rows, [{"ts": 120, "rate": 9000}, {"ts": 300, "rate": 12000}])
            self.assertEqual(summary["24h"]["avg"], 10500)
            self.assertEqual(summary["7d"]["samples"], 2)

    def test_dell_uses_ssh_proxy_without_wallet_credentials(self):
        config = wownero_lan.worker_config("DELL 5400", "proxy-access-token", 4)
        self.assertEqual(config["cpu"]["rx/wow"], [-1] * 4)
        self.assertEqual(config["http"]["host"], "127.0.0.1")
        self.assertEqual(config["pools"], [{
            "url": "127.0.0.1:34571", "user": "DELL 5400",
            "pass": "proxy-access-token", "algo": "rx/wow",
        }])
