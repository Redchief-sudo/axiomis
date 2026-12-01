"""Regression coverage for Rev.2.2 review findings; standard-library only."""
import hashlib
import sqlite3
import shutil
import sys
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core.config import Config
from core.store import source_fingerprint
from main import replay
from risk.engine import RiskEngine
from test_remediation import write_csv, two_trades


class Rev22Tests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.csv = Path(self.temp.name) / 'sample.csv'
        self.db = Path(self.temp.name) / 'sample.sqlite'

    def test_flat_volume_does_not_qualify_as_early_trend(self):
        write_csv(self.csv, [100 + i / 5 for i in range(30)], [3000] * 30)
        result = replay(self.csv, self.db)
        self.assertEqual(result['fill_count'], 0)
        with sqlite3.connect(self.db) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM observations WHERE state='early_trend'").fetchone()[0], 0)

    def test_default_volume_requires_above_baseline(self):
        self.assertGreater(Config().early_trend_volume_ratio, Decimal('1'))
        with self.assertRaisesRegex(ValueError, 'must exceed baseline'):
            Config(early_trend_volume_ratio='1')

    def test_cost_guard_rejects_exhausted_drawdown_budget(self):
        with self.assertRaisesRegex(ValueError, 'round-trip cost'):
            Config(max_exposure='0.90', fee_bps='300', slippage_bps='100')
        # No fees/slippage never triggers the budget-based refusal.
        Config(max_exposure='0.90', fee_bps='0', slippage_bps='0')

    def test_provenance_after_appended_data_and_noop(self):
        prices, volumes = two_trades()
        write_csv(self.csv, prices[:15], volumes[:15])
        old_hash = hashlib.sha256(self.csv.read_bytes()).hexdigest()
        replay(self.csv, self.db, max_bars=9)
        write_csv(self.csv, prices, volumes)
        new_hash = hashlib.sha256(self.csv.read_bytes()).hexdigest()
        replay(self.csv, self.db)
        replay(self.csv, self.db)  # No new bars is still an audited invocation.
        with sqlite3.connect(self.db) as db:
            rows = db.execute('SELECT input_hash,total_input_bars,start_sequence,end_sequence,status '
                              'FROM replay_inputs ORDER BY id').fetchall()
        self.assertEqual(rows, [(old_hash, 15, 0, 9, 'COMPLETED'),
                                (new_hash, len(prices), 9, len(prices), 'COMPLETED'),
                                (new_hash, len(prices), len(prices), len(prices), 'COMPLETED')])

    def test_crashed_bar_does_not_advance_provenance(self):
        config = Config(reflexivity_cutoff='0.71')
        prices, volumes = two_trades()
        write_csv(self.csv, prices, volumes)
        replay(self.csv, self.db, config, max_bars=6)
        with sqlite3.connect(self.db) as db:
            db.execute("CREATE TRIGGER fail_fill BEFORE INSERT ON fills "
                       "BEGIN SELECT RAISE(ABORT, 'fault injected'); END")
        with self.assertRaises(sqlite3.IntegrityError):
            replay(self.csv, self.db, config, max_bars=1)
        with sqlite3.connect(self.db) as db:
            self.assertEqual(db.execute('SELECT MAX(sequence) FROM observations').fetchone()[0], 6)
            self.assertEqual(db.execute('SELECT end_sequence,status FROM replay_inputs ORDER BY id DESC LIMIT 1').fetchone(),
                             (6, 'IN_PROGRESS'))
            db.execute('DROP TRIGGER fail_fill')
        replay(self.csv, self.db, config, max_bars=1)
        with sqlite3.connect(self.db) as db:
            self.assertEqual(db.execute('SELECT end_sequence,status FROM replay_inputs ORDER BY id DESC LIMIT 1').fetchone(),
                             (7, 'COMPLETED'))

    def test_dynamic_source_fingerprint_detects_new_runtime_module_without_touching_source(self):
        root = Path(__file__).resolve().parents[1]
        copy = Path(self.temp.name) / 'project'
        shutil.copytree(root, copy, ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
        before = source_fingerprint(copy)
        new_module = copy / 'agents' / 'new_review_module.py'
        new_module.write_text('REVIEW_PROBE = 42\n')
        self.assertNotEqual(before, source_fingerprint(copy))
        new_module.unlink()
        self.assertEqual(before, source_fingerprint(copy))
        # Verify resume refusal using the copied project source fingerprint.
        write_csv(self.csv, [100 + i / 5 for i in range(15)])
        with patch('core.store.source_fingerprint', return_value=before):
            replay(self.csv, self.db, max_bars=2)
        with patch('core.store.source_fingerprint', return_value='altered-runtime-module-hash'):
            with self.assertRaisesRegex(ValueError, 'different schema, source'):
                replay(self.csv, self.db)

    def test_unrelated_python_files_do_not_change_source_fingerprint(self):
        root = Path(__file__).resolve().parents[1]
        copy = Path(self.temp.name) / 'project'
        shutil.copytree(root, copy, ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
        before = source_fingerprint(copy)
        (copy / 'scratch_analysis.py').write_text('x = 1\n')
        (copy / 'notebooks').mkdir()
        (copy / 'notebooks' / 'explore.py').write_text('y = 2\n')
        (copy / 'env' / 'lib').mkdir(parents=True)
        (copy / 'env' / 'lib' / 'dependency.py').write_text('z = 3\n')
        (copy / 'tests' / '_probe.py').write_text('t = 4\n')
        self.assertEqual(before, source_fingerprint(copy))

    def test_strategy_constants_are_validated_and_configurable(self):
        for overrides in [
            {'reflexivity_scale': '0'}, {'reflexivity_cutoff': '1'},
            {'signal_state_window': 3, 'early_trend_min_count': 4},
            {'price_momentum_bars': 11}, {'exhaustion_bars': 11},
            {'price_momentum_bars': '3.5'}, {'early_trend_min_count': 0},
        ]:
            with self.subTest(**overrides), self.assertRaises(ValueError):
                Config(**overrides)
        self.assertNotEqual(Config().reflexivity_scale, Config(reflexivity_scale='2').reflexivity_scale)

    def test_exposure_and_risk_limits_each_can_bind(self):
        c = Config()
        e = Decimal('1000')
        p = Decimal('100')
        def limits(c):
            fee = c.fee_bps / Decimal('10000')
            slip = c.slippage_bps / Decimal('10000')
            loss = p*(1+fee)-p*(1-c.stop_pct)*(1-slip)*(1-fee)
            return e*c.max_exposure/p, e*c.risk_per_trade/loss
        exposure, risk = limits(c)
        self.assertLess(exposure, risk)
        sized = RiskEngine(c).size(e, e, p)
        self.assertLessEqual(sized, exposure)
        c2 = Config(max_exposure='0.90')
        exposure2, risk2 = limits(c2)
        self.assertLess(risk2, exposure2)
        self.assertLessEqual(RiskEngine(c2).size(e, e, p), risk2)


if __name__ == '__main__':
    unittest.main()
