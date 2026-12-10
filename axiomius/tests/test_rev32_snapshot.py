"""Rev.3.2: snapshot reconciliation must never read lifetime FILL history.

All broker responses here are scripted, not evidence from an authenticated account.
"""
import contextlib
import io
import json
import sys
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlparse

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from broker import inspect
from broker.alpaca_paper import AlpacaPaperReadOnly
from broker.integrity import reconcile_order_fills, reconcile_snapshot
from broker.port import BrokerError, OrderRequest, Quote, TradingDisabled
from broker.simulated import SimulatedBroker

D = Decimal


class HistoryRejectingTransport:
    """Pretend there are >10,000 older fills without manufacturing fill data.

    Any activity-history lookup without an order filter is an immediate failure.
    """
    def __init__(self):
        self.calls = []
        self.responses = {
            '/v2/account': {'id': 'paper-test-only', 'currency': 'USD', 'cash': '1234.500',
                            'equity': '2234.500', 'buying_power': '1234.500', 'status': 'ACTIVE'},
            '/v2/positions': [{'symbol': 'SPY', 'qty': '2.000', 'avg_entry_price': '500',
                               'market_value': '1000'}],
            '/v2/clock': {'is_open': False, 'timestamp': '2026-01-04T12:00:00Z',
                          'next_open': '2026-01-05T14:30:00Z', 'next_close': '2026-01-05T21:00:00Z'},
        }

    def __call__(self, url):
        self.calls.append(url)
        path = urlparse(url).path
        if '/activities/' in path:
            raise AssertionError('Snapshot attempted to read lifetime FILL history')
        return self.responses[path]


class SnapshotTests(unittest.TestCase):
    def setUp(self):
        self.transport = HistoryRejectingTransport()
        self.broker = AlpacaPaperReadOnly('scripted-only', 'scripted-only', transport=self.transport)

    def assert_no_activities(self):
        self.assertFalse([url for url in self.transport.calls if '/activities/' in url])

    def test_matching_account_does_not_fetch_lifetime_activities(self):
        outcome = reconcile_snapshot(self.broker, {'SPY': D('2.000')}, expected_cash=D('1234.500'))
        self.assertTrue(outcome.matched)
        self.assertEqual(outcome.differences, ())
        self.assertEqual(outcome.broker_positions[0].quantity, D('2.000'))
        self.assertEqual(outcome.broker_cash, D('1234.500'))
        self.assertFalse(hasattr(outcome, 'activity_count'))
        self.assert_no_activities()
        self.assertEqual(len(self.transport.calls), 2)

    def test_mismatch_does_not_fetch_lifetime_activities(self):
        outcome = reconcile_snapshot(self.broker, {'SPY': D('3')}, expected_cash=D('1'))
        self.assertFalse(outcome.matched)
        self.assertEqual(outcome.differences, ('position_mismatch:SPY', 'cash_mismatch'))
        self.assert_no_activities()

    def test_account_validation_fails_closed_without_lifetime_activity(self):
        self.transport.responses['/v2/account']['status'] = 'SUSPENDED'
        with self.assertRaisesRegex(BrokerError, 'not active'):
            reconcile_snapshot(self.broker, {})
        self.assert_no_activities()

    def test_simulated_snapshot_has_same_no_history_dependency(self):
        sim = SimulatedBroker()
        sim.set_quote(Quote('SPY', D('499'), D('501'), '2026-01-05T15:00:00Z'))
        sim.submit_order(OrderRequest('test', 'SPY', 'buy', D('1')))
        sim.fill('test', D('1'), D('501'))
        def forbidden(*a, **kw):
            raise AssertionError('Snapshot requested broker fill history')
        with patch.object(sim, 'get_activities', side_effect=forbidden):
            snapshot = reconcile_snapshot(sim, {'SPY': D('1')}, expected_cash=D('99499'))
        self.assertTrue(snapshot.matched)

    def test_inspection_command_excludes_activity_count_and_activity_request(self):
        with tempfile.TemporaryDirectory() as temp:
            expected_path = Path(temp) / 'expected.json'
            expected_path.write_text(json.dumps({'SPY': '2.000'}), encoding='utf-8')
            out = io.StringIO()
            with patch.object(inspect.AlpacaPaperReadOnly, 'from_environment', return_value=self.broker), \
                 patch.object(sys, 'argv', ['inspect', '--expected-positions-json', str(expected_path)]), \
                 contextlib.redirect_stdout(out):
                inspect.main()
            result = json.loads(out.getvalue())
            self.assertEqual(result['reconciliation'], {'matched': True, 'differences': []})
            self.assert_no_activities()

    def test_inspection_mismatch_is_controlled_refusal_without_history(self):
        with tempfile.TemporaryDirectory() as temp:
            expected_path = Path(temp) / 'expected.json'
            expected_path.write_text(json.dumps({'SPY': '3'}), encoding='utf-8')
            with patch.object(inspect.AlpacaPaperReadOnly, 'from_environment', return_value=self.broker), \
                 patch.object(sys, 'argv', ['inspect', '--expected-positions-json', str(expected_path)]), \
                 contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()) as err:
                with self.assertRaises(SystemExit) as result:
                    inspect.main()
            self.assertEqual(result.exception.code, 2)
            self.assertIn('reconciliation mismatch', err.getvalue())
            self.assert_no_activities()

    def test_order_reconciliation_still_uses_order_specific_fills(self):
        from test_rev31_broker import ScriptedAlpaca
        adapter = ScriptedAlpaca()
        order, fills = reconcile_order_fills(adapter.broker, 'c1')
        self.assertEqual(order.filled_quantity, D('2'))
        self.assertEqual(len(fills), 2)
        fill_urls = [url for url in adapter.urls if '/activities/' in url]
        self.assertEqual(len(fill_urls), 2)
        self.assertTrue(all('order_id=order-1' in url for url in fill_urls))

    def test_alpaca_adapter_remains_strictly_read_only(self):
        with self.assertRaises(TradingDisabled):
            self.broker.submit_order(OrderRequest('test', 'SPY', 'buy', D('1')))
        with self.assertRaises(TradingDisabled):
            self.broker.cancel_order('order-1')
        self.assertEqual(self.transport.calls, [])


if __name__ == '__main__':
    unittest.main()
