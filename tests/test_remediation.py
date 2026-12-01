"""Forensic regression tests for Rev.2 audit findings."""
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
from unittest.mock import patch

from core.config import Config
from core.store import Ledger, config_fingerprint
from data.ingestion import load_bars_snapshot
from main import replay


def write_csv(path, prices, volumes=None):
    volumes = volumes or ([3000]*3 + [3300,3600,3900,5000] + [800]*5) * ((len(prices)+11)//12)
    with path.open('w', newline='') as fp:
        w = csv.writer(fp)
        w.writerow(['timestamp', 'price', 'volume'])
        for i, price in enumerate(prices):
            w.writerow([(datetime(2026, 1, 1, tzinfo=timezone.utc)+timedelta(minutes=i)).isoformat(),
                        price, volumes[i]])


def two_trades():
    # Two identical trade opportunities separated by a period of low activity.
    volume = [3000]*3 + [3300,3600,3900,5000] + [800]*5 + [3000]*5 + [3300,3600,3900,5000] + [800]*7
    price = [Decimal('100')+Decimal(i)*Decimal('0.2') for i in range(len(volume))]
    return price, volume


class RemediationTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.csv = Path(self.folder.name) / 'market.csv'
        self.db = Path(self.folder.name) / 'ledger.sqlite'

    def test_falling_prices_never_open_even_with_volume_spike(self):
        prices = [Decimal('100') * Decimal('0.97')**i for i in range(40)]
        write_csv(self.csv, prices, [3000]*6 + [5000] + [3000]*33)
        result = replay(self.csv, self.db)
        self.assertEqual(result['fill_count'], 0)
        self.assertEqual(result['position_qty'], '0')

    def test_multiple_trades_record_individual_and_cumulative_pnl(self):
        prices, volumes = two_trades()
        write_csv(self.csv, prices, volumes)
        out = replay(self.csv, self.db)
        with sqlite3.connect(self.db) as db:
            buys = db.execute("SELECT quantity,price,fee FROM fills WHERE side='buy' ORDER BY sequence").fetchall()
            sells = db.execute("SELECT quantity,price,fee,realized_pnl FROM fills WHERE side='sell' ORDER BY sequence").fetchall()
        self.assertGreaterEqual(len(buys), 2)
        self.assertEqual(len(sells), 2)
        per_trade = []
        for buy, sell in zip(buys, sells):
            pnl = (Decimal(sell[1])-Decimal(buy[1]))*Decimal(buy[0])-Decimal(buy[2])-Decimal(sell[2])
            self.assertEqual(Decimal(sell[3]), pnl)
            per_trade.append(pnl)
        self.assertEqual(Decimal(out['realized_pnl']), sum(per_trade, Decimal('0')))

    def test_append_only_resume_matches_fresh(self):
        prices, volumes = two_trades()
        write_csv(self.csv, prices[:15], volumes[:15])
        replay(self.csv, self.db)
        write_csv(self.csv, prices, volumes)
        resumed = replay(self.csv, self.db)
        fresh = replay(self.csv, Path(self.folder.name)/'fresh.sqlite')
        self.assertEqual({k:v for k,v in resumed.items() if k != 'db'},
                         {k:v for k,v in fresh.items() if k != 'db'})

    def test_changed_processed_prefix_rejected(self):
        prices, volumes = two_trades()
        write_csv(self.csv, prices, volumes)
        replay(self.csv, self.db, max_bars=6)
        prices[0] = Decimal('999')
        write_csv(self.csv, prices, volumes)
        with self.assertRaisesRegex(ValueError, 'input data prefix'):
            replay(self.csv, self.db)

    def test_strategy_source_change_refused(self):
        prices, volumes = two_trades()
        write_csv(self.csv, prices, volumes)
        replay(self.csv, self.db, max_bars=6)
        with patch('core.store.source_fingerprint', return_value='simulated-edited-source'):
            with self.assertRaisesRegex(ValueError, 'different schema, source'):
                replay(self.csv, self.db)

    def test_pending_sell_without_inventory_refused_without_advancing(self):
        write_csv(self.csv, [100+i/5 for i in range(15)])
        replay(self.csv, self.db, max_bars=2)
        with sqlite3.connect(self.db) as db:
            db.execute("UPDATE meta SET value='sell' WHERE key='pending'")
        with self.assertRaisesRegex(RuntimeError, 'Inconsistent persisted pending'):
            replay(self.csv, self.db)
        with sqlite3.connect(self.db) as db:
            self.assertEqual(db.execute('SELECT MAX(sequence) FROM observations').fetchone()[0], 2)

    def test_pending_buy_while_holding_refused(self):
        prices, volumes = two_trades()
        write_csv(self.csv, prices, volumes)
        replay(self.csv, self.db, max_bars=8)
        with sqlite3.connect(self.db) as db:
            self.assertNotEqual(db.execute("SELECT value FROM meta WHERE key='qty'").fetchone()[0], '0')
            db.execute("UPDATE meta SET value='buy' WHERE key='pending'")
        with self.assertRaisesRegex(RuntimeError, 'Inconsistent persisted pending'):
            replay(self.csv, self.db)

    def test_insufficient_cash_buy_rejection_is_recorded(self):
        prices, volumes = two_trades()
        write_csv(self.csv, prices, volumes)
        # Quantity step exceeds exposure allocation: signal exists but cannot buy one unit.
        out = replay(self.csv, self.db, Config(quantity_step=Decimal('1000000')))
        self.assertEqual(out['fill_count'], 0)
        with sqlite3.connect(self.db) as db:
            reasons = db.execute("SELECT reason FROM events WHERE event_type='buy_rejected'").fetchall()
        self.assertIn(('insufficient_cash_or_quantity',), reasons)

    def test_drawdown_stop_is_explicit_and_stays_latched(self):
        prices, volumes = two_trades()
        prices[8] = Decimal('65')  # First buy at seq 8, then a gap exceeding risk budget.
        prices[9] = Decimal('65')
        prices[10] = Decimal('65')
        write_csv(self.csv, prices, volumes)
        out = replay(self.csv, self.db)
        self.assertEqual(out['risk_status'], 'DRAWDOWN_STOPPED')
        with sqlite3.connect(self.db) as db:
            trips = db.execute("SELECT sequence FROM events WHERE event_type='risk_stop'").fetchall()
            post = db.execute("SELECT decision FROM observations WHERE sequence > ?", (trips[0][0],)).fetchall()
            late_buys = db.execute("SELECT COUNT(*) FROM fills WHERE side='buy' AND sequence > ?", (trips[0][0],)).fetchone()[0]
        self.assertEqual(len(trips), 1)
        self.assertEqual(late_buys, 0)
        self.assertTrue(any(decision[0] == 'risk_stopped' for decision in post))

    def test_concurrent_lock_refuses(self):
        write_csv(self.csv, [100+i/5 for i in range(15)])
        bars, digest = load_bars_snapshot(self.csv)
        ledger = Ledger(self.db, Config(), digest)
        try:
            with self.assertRaisesRegex(RuntimeError, 'already in use'):
                replay(self.csv, self.db)
        finally:
            ledger.close()
        replay(self.csv, self.db)

    def test_atomic_bar_write_rolls_back_on_injected_failure(self):
        config = Config(reflexivity_cutoff='0.71')
        prices, volumes = two_trades()
        write_csv(self.csv, prices, volumes)
        replay(self.csv, self.db, config, max_bars=6)
        with sqlite3.connect(self.db) as db:
            db.execute("CREATE TRIGGER break_fill BEFORE INSERT ON fills BEGIN SELECT RAISE(ABORT, 'injected failure'); END")
        with self.assertRaises(sqlite3.IntegrityError):
            replay(self.csv, self.db, config, max_bars=1)
        with sqlite3.connect(self.db) as db:
            self.assertEqual(db.execute('SELECT MAX(sequence) FROM observations').fetchone()[0], 6)
            self.assertEqual(db.execute("SELECT value FROM meta WHERE key='pending'").fetchone()[0], 'buy')
            db.execute('DROP TRIGGER break_fill')
        replay(self.csv, self.db, config, max_bars=1)
        with sqlite3.connect(self.db) as db:
            self.assertEqual(db.execute('SELECT MAX(sequence) FROM observations').fetchone()[0], 7)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM fills').fetchone()[0], 1)

    def test_decimal_config_and_invalid_fee(self):
        self.assertEqual(config_fingerprint(Config(risk_per_trade='0.010')),
                         config_fingerprint(Config(risk_per_trade='0.01')))
        for kwargs in ({'risk_per_trade': 0.01}, {'fee_bps': Decimal('50000')},
                       {'slippage_bps': Decimal('10000')}, {'state_window': 4}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                Config(**kwargs)

    def test_file_snapshot_hash_consistent(self):
        write_csv(self.csv, [100+i for i in range(5)])
        bars, sha = load_bars_snapshot(self.csv)
        import hashlib
        self.assertEqual(sha, hashlib.sha256(self.csv.read_bytes()).hexdigest())
        self.assertEqual(len(bars), 5)

    def test_gap_loss_exceeds_stop_is_not_masked(self):
        prices, volumes = two_trades()
        prices[9] = Decimal('50')
        prices[10] = Decimal('50')
        write_csv(self.csv, prices, volumes)
        replay(self.csv, self.db)
        with sqlite3.connect(self.db) as db:
            sells = db.execute("SELECT realized_pnl FROM fills WHERE side='sell'").fetchall()
        self.assertTrue(sells)
        self.assertLess(Decimal(sells[0][0]), 0)


if __name__ == '__main__':
    unittest.main()
