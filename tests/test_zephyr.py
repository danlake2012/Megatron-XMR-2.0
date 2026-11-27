import io
import subprocess
import sys
import tempfile
import unittest
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import Mock, patch

from megatron_xmr2 import zephyr
from megatron_xmr2.zephyr_telemetry import HashrateWindow, SyncProgress, ZephyrTelemetry, estimates


class WalletTests(unittest.TestCase):
    def test_offline_unlock_preserves_address_balance_and_saved_history(self):
        session = zephyr.WalletSession()
        responses = {
            "get_address": {"address": "ZEPHYR-fixture"},
            "get_balance": {"balances": [{"asset_type": "ZPH", "balance": 5, "unlocked_balance": 3}]},
            "get_height": {"height": 1234},
            "get_transfers": {"in": []},
        }
        def reply(_, method, params=None, opener=None):
            if method == "get_transfers":
                self.assertFalse(params["pool"])
            return responses[method]
        with patch.object(zephyr.WalletSession, "connected", True), \
             patch.object(zephyr, "daemon_info", side_effect=OSError("offline")), \
             patch.object(zephyr, "rpc", side_effect=reply), \
             patch.object(zephyr, "new_block_rewards", return_value=[]):
            result = session.snapshot(refresh=True)
        self.assertEqual(result["address"], "ZEPHYR-fixture")
        self.assertEqual(result["balances"]["ZPH"], (5, 3))
        self.assertEqual(result["transfers"], [])
        self.assertIn("saved wallet data", result["warnings"][0])

    def test_history_error_does_not_discard_balance(self):
        session = zephyr.WalletSession()
        with patch.object(zephyr.WalletSession, "connected", True), \
             patch.object(zephyr, "daemon_info", return_value={"synchronized": True, "height": 100}), \
             patch.object(zephyr, "rpc", side_effect=[{"address": "ZEPHYR-fixture"},
                 {}, {"height": 100}, RuntimeError("history failed")]), \
             patch.object(zephyr, "new_block_rewards") as alarm:
            result = session.snapshot()
        self.assertEqual(result["balances"]["ZPH"], (0, 0))
        self.assertIsNone(result["transfers"])
        self.assertIn("Transaction history unavailable.", result["warnings"])
        alarm.assert_not_called()

    def test_existing_wallet_pair_required(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            keys = folder / "original.keys"
            keys.touch()
            with self.assertRaises(RuntimeError):
                zephyr.find_wallet(folder)
            (folder / "original").touch()
            self.assertEqual(zephyr.find_wallet(folder), folder / "original")
            self.assertEqual(keys.stat().st_size, 0)

    def test_open_wallet_is_reported_before_launch(self):
        with tempfile.TemporaryDirectory() as tmp:
            wallet = Path(tmp) / "sample"
            keys = wallet.with_suffix(".keys")
            keys.touch()
            child = subprocess.Popen(
                [sys.executable, "-u", "-c",
                 "import fcntl,sys; f=open(sys.argv[1],'r+b'); "
                 "fcntl.lockf(f,fcntl.LOCK_EX); print('locked'); sys.stdin.read()", str(keys)],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
            )
            try:
                self.assertEqual(child.stdout.readline().strip(), "locked")
                with patch.object(zephyr, "find_wallet", return_value=wallet), \
                     patch.object(zephyr, "launch_wallet_rpc") as launch:
                    with self.assertRaisesRegex(RuntimeError, "Another Zephyr wallet session"):
                        zephyr.WalletSession().unlock("fixture")
                    launch.assert_not_called()
            finally:
                child.communicate(timeout=5)
            self.assertFalse(zephyr.wallet_in_use(wallet))

    def test_startup_diagnostics_discard_unrecognized_output(self):
        child = Mock(stdout=io.BytesIO(b"private material: fixture-value\ninvalid password\n"))
        startup = zephyr.WalletStartup(child)
        startup.reader.join(timeout=1)
        self.assertEqual(startup.message, "Zephyr rejected the wallet password. Check it and try again.")
        self.assertTrue(child.stdout.closed)

    def test_zephyr_v23_balance_contract(self):
        self.assertEqual(zephyr.balance_rows({}), {"ZPH": (0, 0)})
        self.assertEqual(zephyr.balance_rows({"balances": []}), {"ZPH": (0, 0)})
        with self.assertRaises(ValueError):
            zephyr.balance_rows({"balances": None})
        self.assertEqual(zephyr.balance_rows({"balances": [
            {"asset_type": "ZPH", "balance": 1_500_000_000_000, "unlocked_balance": 1_000_000_000_000}
        ]}), {"ZPH": (1_500_000_000_000, 1_000_000_000_000)})
        with self.assertRaises(ValueError):
            zephyr.balance_rows({"unlocked_balance": 0})

    def test_wallet_allowlist_blocks_write_and_private_methods(self):
        for method in ("query_key", "transfer", "make_wallet"):
            with self.assertRaises(ValueError):
                zephyr.rpc("http://127.0.0.1:8080", method)

    def test_transfers_exclude_sensitive_fields(self):
        transactions = zephyr.transfer_rows({"out": [
            {"txid": "synthetic", "type": "out", "timestamp": 12, "destinations": ["ignored"]}
        ]})
        self.assertNotIn("destinations", transactions[0])
        self.assertEqual(transactions[0]["direction"], "out")


class ControlsTests(unittest.TestCase):
    def setUp(self):
        self.controls = zephyr.MiningControls()

    def test_unsynced_node_never_stops_monero(self):
        with patch.object(zephyr, "action_lock", return_value=nullcontext()), \
             patch.object(zephyr, "daemon_info", return_value={"height": 1, "synchronized": False}), \
             patch.object(zephyr, "ctl") as system:
            with self.assertRaisesRegex(RuntimeError, "synchronizing"):
                self.controls.stop_monero("ZEPHYR-test")
            system.assert_not_called()

    def test_reject_duplicate_miner(self):
        with patch.object(zephyr, "action_lock", return_value=nullcontext()), \
             patch.object(self.controls, "validate_zephyr"), \
             patch.object(zephyr, "running", return_value=True), \
             patch.object(zephyr, "start_transient") as start:
            with self.assertRaisesRegex(RuntimeError, "Another local miner"):
                self.controls.start_zephyr("ZEPHYR-test", 1, True)
            start.assert_not_called()

    def test_failed_miner_verification_rolls_back_zephyr(self):
        with patch.object(zephyr, "action_lock", return_value=nullcontext()), \
             patch.object(self.controls, "validate_zephyr"), \
             patch.object(zephyr, "running", return_value=False), \
             patch.object(zephyr, "port_open", return_value=False), \
             patch.object(zephyr, "local_xmrig_running", return_value=False), \
             patch.object(zephyr, "zephyr_mining_active", return_value=False), \
             patch.object(zephyr, "request", return_value={"status": "OK"}) as start, \
             patch.object(zephyr, "zephyr_mining_status", return_value={"active": True, "address": "ZEPHYR-test"}), \
             patch.object(zephyr, "wait_until", side_effect=RuntimeError("timeout")), \
             patch.object(zephyr, "stop_native_zephyr") as stop:
            with self.assertRaisesRegex(RuntimeError, "timeout"):
                self.controls.start_zephyr("ZEPHYR-test", 1, True)
            self.assertEqual(start.call_args.args[0], zephyr.ZEPH_RPC + "/start_mining")
            self.assertIs(start.call_args.args[1]["do_background_mining"], False)
            stop.assert_called_once_with()

    def test_daemon_lifecycle_guards(self):
        with patch.object(zephyr, "action_lock", return_value=nullcontext()), \
             patch.object(zephyr, "running", return_value=False), \
             patch.object(zephyr, "port_open", return_value=True), \
             patch.object(zephyr, "start_transient") as start:
            with self.assertRaisesRegex(RuntimeError, "already in use"):
                self.controls.start_daemon()
            start.assert_not_called()
        with patch.object(zephyr, "action_lock", return_value=nullcontext()), \
             patch.object(zephyr, "running", return_value=True), \
             patch.object(zephyr, "ctl") as system:
            with self.assertRaisesRegex(RuntimeError, "Stop the Zephyr miner"):
                self.controls.stop_daemon()
            system.assert_not_called()


class DataTests(unittest.TestCase):
    def test_rolling_hashrate_preserves_dips_and_resets(self):
        samples = HashrateWindow()
        self.assertEqual(samples.observe(True, 15, 7000, 0), (7000, 1))
        self.assertEqual(samples.observe(True, 15, 550, 5), (3775, 2))
        self.assertEqual(samples.observe(True, 15, 0, 10), (550, 3))
        self.assertEqual(samples.observe(True, 14, 5000, 15), (5000, 1))
        self.assertEqual(samples.observe(False, None, None, 20), (None, 0))
        self.assertEqual(samples.observe(True, 14, 6000, 30), (6000, 1))
        self.assertEqual(samples.observe(True, 14, 6500, 211), (6500, 1))

    def test_sync_rate_eta_and_daemon_reset(self):
        tracker = SyncProgress()
        self.assertIsNone(tracker.observe({"height": 100, "target_height": 1000}, 5)["eta"])
        progress = tracker.observe({"height": 200, "target_height": 1000}, 15)
        self.assertEqual((progress["fraction"], progress["speed"], progress["eta"]), (.2, 10, 80))
        self.assertIsNone(tracker.observe(None, 20))
        self.assertIsNone(tracker.observe({"height": 200, "target_height": 1000}, 25)["eta"])
        complete = tracker.observe({"height": 1000, "target_height": 0, "synchronized": True}, 50)
        self.assertEqual(complete["fraction"], 1)
        self.assertIsNone(complete["eta"])

    def test_missing_metrics(self):
        self.assertEqual(estimates(9000, None, None, None, None, .1174)["probabilities"],
                         [None, None, None])

    def test_verified_projection(self):
        result = estimates(1, 86400, 2, 25, 100, .2)
        self.assertEqual(result["expected"], 1)
        self.assertAlmostEqual(result["probabilities"][0], .6321205588285577)
        self.assertEqual(result["block_value"], 50)
        self.assertAlmostEqual(result["net"], 49.52)

    def test_coin_history_file_is_separate_and_omits_unknown(self):
        with tempfile.TemporaryDirectory() as tmp:
            monitor = ZephyrTelemetry(Path(tmp) / "zeph.sqlite3")
            self.assertEqual(monitor.history(None, 120), ([], {}))
            self.assertFalse(monitor.history_path.exists())
            history, summary = monitor.history(1234, 120)
            self.assertEqual(history, [{"ts": 120, "rate": 1234}])
            self.assertEqual(summary["24h"]["samples"], 1)
