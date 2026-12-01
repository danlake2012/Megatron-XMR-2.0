import unittest
from unittest.mock import Mock, patch

from megatron_xmr2.farm import WORKERS
from megatron_xmr2.wownero_miner import WowMiner


class StartAllTest(unittest.TestCase):
    def test_running_farm_skips_startup_and_unlock(self):
        miner = Mock()
        self.assertIn("already running", WowMiner.start_all(miner, None, 11, WORKERS))
        miner.start.assert_not_called()
        miner.lan.connect_worker.assert_not_called()

    @patch("megatron_xmr2.wownero_miner.ready", return_value=True)
    @patch("megatron_xmr2.wownero_miner.info")
    def test_offline_worker_does_not_block_next(self, info, ready):
        miner = Mock()
        miner.active.return_value = True
        miner.lan.running.side_effect = [True, False, False]
        miner.lan.connect_worker.side_effect = [RuntimeError("offline"), "OPTIMUS is hashing"]
        result = WowMiner.start_all(miner, None, 11, WORKERS)
        self.assertIn("DELL 5420 failed", result)
        self.assertIn("OPTIMUS is hashing", result)
        miner.start.assert_not_called()
