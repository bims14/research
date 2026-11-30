import math
import os
import sys
import unittest
from pathlib import Path

os.environ.setdefault("DRIVEE_WORK", "/tmp")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from evaluate import bucket, tilt, value
from recommend import recommend


class EconomicModelTest(unittest.TestCase):
    def test_stress_scenarios(self):
        self.assertAlmostEqual(tilt(.4, 0, 1.1), .4)
        self.assertGreater(tilt(.4, .1, .45), tilt(.4, .1, 1.1))
        self.assertEqual(bucket(0), 1)

    def test_economics(self):
        row = {"pickup": 2, "km": 6, "trip": 12}
        computed = value(row, 400, .4, .8, 60, 6, 15, (.1, 10, 70))
        self.assertAlmostEqual(computed["done"], .32)
        self.assertAlmostEqual(computed["abort"], .08)
        self.assertAlmostEqual(computed["revenue"], 128)
        self.assertTrue(math.isfinite(computed["hourly"]))
        loss = value(row, 400, 0, .8, 60, 6, 15, (.1, 10, 70))
        self.assertEqual(loss["seconds"], 75)
        self.assertLess(loss["margin"], 0)

    def test_supported_prices_and_downside(self):
        base = {"supported": True, "hourly": 450, "margin": 100, "win": .50, "done": .45}
        good = dict(base, hourly=490, margin=110)
        bad = dict(good, win=.46)
        predictions = {300: {"stress": base}, 320: {"stress": good}, 330: {"stress": bad}}
        self.assertEqual(recommend(300, [300, 330], predictions)["recommended_price"], 300)
        self.assertEqual(recommend(300, [300, 320, 330], predictions)["recommended_price"], 320)
        self.assertIsNone(recommend(300, [320, 330], predictions)["recommended_price"])


if __name__ == "__main__":
    unittest.main()
