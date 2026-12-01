import csv
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import sqlite3
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

from main import replay
from core.config import Config
from data.ingestion import load_bars
from risk.engine import RiskEngine
from execution.executor import ReplayExecutor


def sample_csv(path, volumes=None, prices=None):
    volumes = volumes or [3000] * 3 + [3300, 3600, 3900, 5000] + [800] * 5
    prices = prices or [100 + i * 0.2 for i in range(len(volumes))]
    with open(path, 'w', newline='') as file:
        writer = csv.writer(file)
        writer.writerow(['timestamp','price','volume'])
        for idx, (price, volume) in enumerate(zip(prices, volumes)):
            timestamp = (datetime(2026, 1, 1, tzinfo=timezone.utc) + timedelta(minutes=idx)).isoformat()
            writer.writerow([timestamp, price, volume])


class ReplayTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.csv_path = Path(self.tmp.name) / 'bars.csv'
        self.db_path = Path(self.tmp.name) / 'results.sqlite'
        sample_csv(self.csv_path)

    def test_resume_exactly_once(self):
        first = replay(self.csv_path, self.db_path, max_bars=7)
        self.assertEqual(first['observations'], 7)
        second = replay(self.csv_path, self.db_path)
        self.assertEqual(second['observations'], 12)
        again = replay(self.csv_path, self.db_path)
        self.assertEqual(second, again)
        with sqlite3.connect(self.db_path) as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM observations').fetchone()[0], 12)
            self.assertEqual(db.execute('SELECT COUNT(DISTINCT timestamp) FROM observations').fetchone()[0], 12)

    def test_resumed_same_as_single_run(self):
        replay(self.csv_path, self.db_path, max_bars=8)
        resumed = replay(self.csv_path, self.db_path)
        fresh = replay(self.csv_path, Path(self.tmp.name) / 'fresh.sqlite')
        self.assertEqual({k:v for k,v in resumed.items() if k != 'db'},
                         {k:v for k,v in fresh.items() if k != 'db'})

    def test_no_same_observation_fill(self):
        result = replay(self.csv_path, self.db_path)
        self.assertGreaterEqual(result['fill_count'], 1)
        with sqlite3.connect(self.db_path) as db:
            fills = db.execute('SELECT sequence,side FROM fills ORDER BY sequence').fetchall()
            self.assertTrue(all(seq >= 2 for seq, _ in fills))
            self.assertTrue(any(side == 'buy' for _, side in fills))
            self.assertTrue(any(side == 'sell' for _, side in fills))
            self.assertEqual(db.execute('SELECT COUNT(*) FROM fills f JOIN observations o ON f.sequence = o.sequence WHERE o.decision = ? AND f.side = ?', ('buy','buy')).fetchone()[0], 0)

    def test_source_change_rejected(self):
        replay(self.csv_path, self.db_path, max_bars=2)
        self.csv_path.write_text(self.csv_path.read_text().replace(',3000\n', ',3001\n', 1))
        with self.assertRaisesRegex(ValueError, 'do not match input data prefix'):
            replay(self.csv_path, self.db_path)

    def test_configuration_change_rejected(self):
        replay(self.csv_path, self.db_path, max_bars=2)
        with self.assertRaisesRegex(ValueError, 'different schema, source, or configuration'):
            replay(self.csv_path, self.db_path, Config(fee_bps=Decimal('20')))

    def test_invalid_data_rejected(self):
        self.csv_path.write_text('timestamp,price,volume\n2026-01-01T00:00:00Z,100,4\n2026-01-01T00:00:00Z,101,4\n')
        with self.assertRaisesRegex(ValueError, 'strictly increase'):
            load_bars(self.csv_path)
        self.csv_path.write_text('timestamp,price,volume\n2026-01-01T00:00:00Z,NaN,4\n2026-01-01T00:01:00Z,101,4\n')
        with self.assertRaisesRegex(ValueError, 'nonfinite'):
            load_bars(self.csv_path)

    def test_risk_controls_and_exact_quantity(self):
        cfg = Config()
        risk = RiskEngine(cfg)
        self.assertTrue(risk.allow_trade(Decimal('960'), Decimal('1000')))
        self.assertFalse(risk.allow_trade(Decimal('950'), Decimal('1000')))
        qty = risk.size(Decimal('1000'), Decimal('1000'), Decimal('100'))
        self.assertGreater(qty, 0)
        self.assertLessEqual(qty * Decimal('100'), Decimal('250'))
        self.assertEqual(qty % cfg.quantity_step, 0)
        self.assertLessEqual(qty * (Decimal('100') * Decimal('1.001') - Decimal('100') * Decimal('0.98') * Decimal('0.9995') * Decimal('0.999')), Decimal('10'))

    def test_slippage_fees_side(self):
        ex = ReplayExecutor(Config())
        buy, fraction = ex.quote_fill('buy', Decimal('100'))
        sell, _ = ex.quote_fill('sell', Decimal('100'))
        self.assertEqual(buy, Decimal('100.0500'))
        self.assertEqual(sell, Decimal('99.9500'))
        self.assertEqual(fraction, Decimal('0.001'))

    def test_no_unclosed_position_assumed_closed(self):
        sample_csv(self.csv_path, [3000]*3+[3300,3600,3900,5000,5200,5400])
        result = replay(self.csv_path, self.db_path)
        self.assertGreater(Decimal(result['position_qty']), 0)
        self.assertGreater(Decimal(result['marked_equity']), Decimal(result['cash']))

    def test_reject_negative_processing_limit(self):
        with self.assertRaisesRegex(ValueError, 'negative'):
            replay(self.csv_path, self.db_path, max_bars=-1)


class AccountingTests(unittest.TestCase):
    def test_completed_trade_cash_and_realized_pnl(self):
        with tempfile.TemporaryDirectory() as folder:
            csv_path = Path(folder) / 'bars.csv'
            db_path = Path(folder) / 'ledger.db'
            sample_csv(csv_path)
            output = replay(csv_path, db_path)
            with sqlite3.connect(db_path) as db:
                fills = db.execute('SELECT side,quantity,price,fee,realized_pnl FROM fills ORDER BY sequence').fetchall()
            self.assertEqual([r[0] for r in fills], ['buy','sell'])
            buy, sell = fills
            self.assertEqual(Decimal(buy[1]), Decimal(sell[1]))
            expected_pnl = ((Decimal(sell[2])-Decimal(buy[2]))*Decimal(buy[1])
                            -Decimal(buy[3])-Decimal(sell[3]))
            self.assertEqual(Decimal(sell[4]), expected_pnl)
            self.assertEqual(Decimal(output['cash']), Decimal('100000')+expected_pnl)
            self.assertEqual(Decimal(output['realized_pnl']), expected_pnl)

    def test_nonfinite_config_is_rejected(self):
        with self.assertRaises(ValueError):
            Config(risk_per_trade=Decimal('NaN'))

if __name__ == "__main__":
    unittest.main()
