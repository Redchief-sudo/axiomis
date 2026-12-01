"""Rev.2.3 regressions: effective signal gate, cost headroom, isolated provenance."""
import shutil
import sys
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from agents.momentum_agent import momentum_decision
from core.config import Config
from core.store import SCHEMA_VERSION, source_fingerprint
from intelligence.reflexivity import compute_reflexivity


class Rev23Tests(unittest.TestCase):
    def test_default_reflexivity_actually_filters_borderline_signal(self):
        c = Config()
        self.assertEqual(c.reflexivity_cutoff, Decimal('0.80'))
        self.assertGreater(c.reflexivity_cutoff * c.reflexivity_scale,
                           c.early_trend_volume_ratio)
        # 1.10x recent volume is early_trend but below the new 0.80 cutoff.
        features = {'volume': Decimal('110'), 'price': Decimal('103')}
        reflexivity = compute_reflexivity(features, 'early_trend', [Decimal('100')]*3, c)
        self.assertEqual(reflexivity, Decimal('1.1') / c.reflexivity_scale)
        states = ['early_trend'] * 5
        prices = [Decimal('100'), Decimal('101'), Decimal('102')]
        self.assertEqual(momentum_decision('early_trend', states, reflexivity, prices,
                                           features['price'], c), 'hold')
        loose = Config(reflexivity_cutoff='0.71')
        self.assertEqual(momentum_decision('early_trend', states, reflexivity, prices,
                                           features['price'], loose), 'long')

    def test_breakout_strength_can_pass_default_gate(self):
        c = Config()
        strength = compute_reflexivity({'volume': Decimal('150')}, 'breakout',
                                       [Decimal('100')] * 3, c)
        self.assertGreater(strength, c.reflexivity_cutoff)

    def test_cost_budget_half_headroom_rejected_and_lower_cost_accepted(self):
        with self.assertRaisesRegex(ValueError, 'half the drawdown budget'):
            Config(max_exposure='0.90', fee_bps='100', slippage_bps='50')
        Config(max_exposure='0.90', fee_bps='50', slippage_bps='25')
        Config(max_exposure='0.90', fee_bps='0', slippage_bps='0')

    def test_only_runtime_modules_and_entrypoint_fingerprinted(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / 'project'
            shutil.copytree(Path(__file__).resolve().parents[1], root,
                            ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
            original = source_fingerprint(root)
            (root / 'scratch_analysis.py').write_text('experiment = 1\n')
            (root / 'notebooks').mkdir()
            (root / 'notebooks' / 'analyze.py').write_text('experiment = 2\n')
            self.assertEqual(original, source_fingerprint(root))
            (root / 'main.py').write_text((root / 'main.py').read_text() + '\n# changed\n')
            self.assertNotEqual(original, source_fingerprint(root))

    def test_new_nested_runtime_module_changes_fingerprint(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / 'project'
            shutil.copytree(Path(__file__).resolve().parents[1], root,
                            ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
            original = source_fingerprint(root)
            nested = root / 'intelligence' / 'models'
            nested.mkdir()
            (nested / 'experimental.py').write_text('x = 1\n')
            self.assertNotEqual(original, source_fingerprint(root))

    def test_schema_version_changes_to_require_new_ledger(self):
        self.assertEqual(SCHEMA_VERSION, '7')


if __name__ == '__main__':
    unittest.main()
