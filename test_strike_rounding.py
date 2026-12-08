"""Exercise live runner rounding without importing broker/Sheet startup code."""
import ast
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
import unittest

from short_strangle.engine import strikes

ROOT = Path(__file__).resolve().parent
RUNNERS = ('today_test.py', 'next_expiry_straddle.py', 'monthly_expiry_straddle.py')


def runner_rounding(filename):
    tree = ast.parse((ROOT / filename).read_text(encoding='utf-8-sig'))
    function = next(node for node in tree.body
                    if isinstance(node, ast.FunctionDef) and node.name == 'nearest_atm')
    namespace = {}
    exec(compile(ast.Module(body=[function], type_ignores=[]), filename, 'exec'), namespace)
    return namespace['nearest_atm']


class StrikeRoundingTests(unittest.TestCase):
    def test_all_fixed_expiries_use_nearest_hundred_half_up(self):
        for filename in RUNNERS:
            nearest = runner_rounding(filename)
            for spot, expected in [(25024.99, 25000), (25025, 25000),
                                   (25049.99, 25000), (25050, 25100),
                                   (25149.99, 25100), (25150, 25200)]:
                with self.subTest(filename=filename, spot=spot):
                    self.assertEqual(nearest(spot), expected)

    def test_fixed_runners_match_independent_decimal_rounding(self):
        for filename in RUNNERS:
            nearest = runner_rounding(filename)
            for quarter in range(80000, 120001):
                spot = Decimal(quarter) / 4
                expected = int((spot / 100).quantize(Decimal('1'), rounding=ROUND_HALF_UP)) * 100
                self.assertEqual(nearest(float(spot)), expected)

    def test_strangle_rounds_each_distance_target_not_the_spot(self):
        for spot in [25000, 25049.95, 25050, 25150]:
            for distance in [1, 1.5, 2]:
                s, d = Decimal(str(spot)), Decimal(str(distance)) / 100
                expected = tuple(int((target / 100).quantize(Decimal('1'), rounding=ROUND_HALF_UP)) * 100
                                 for target in [s * (1 + d), s * (1 - d)])
                self.assertEqual(strikes(spot, distance), expected)
        self.assertEqual(strikes(25000, 1), (25300, 24800))
        self.assertEqual(strikes(25050, 2), (25600, 24500))


if __name__ == '__main__':
    unittest.main()
