import unittest
from megatron_xmr2.farm import Reading, rate_from, parse


class TestFarmTelemetry(unittest.TestCase):
    def test_60_second_average(self):
        self.assertEqual(rate_from({"hashrate":{"total":[900,1200,1400]}}),1200)
    def test_zero_rate_is_not_live(self):
        self.assertIsNone(rate_from({"hashrate":{"total":[0,0,0]}}))
    def test_online_expires(self):
        r=Reading("TEST","localhost",rate=1200,when=100)
        self.assertTrue(r.is_live(110))
        self.assertFalse(r.is_live(136))
    def test_error_is_offline(self):
        r=parse("TEST","localhost",{"miner":None,"error":"connection failed"})
        self.assertFalse(r.is_live())


if __name__=="__main__":
    unittest.main()
