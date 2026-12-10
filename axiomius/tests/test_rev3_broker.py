"""Rev.3 isolated broker conformance and paper read-only tests."""
import json
import ast
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import unittest
from decimal import Decimal
from urllib.parse import urlparse, parse_qs

from broker.alpaca_paper import AlpacaPaperReadOnly, PAPER, DATA
from broker.integrity import reconcile_snapshot, recover_by_client_order_id, reconcile_order_fills
from broker.port import (Account, BrokerPort, BrokerUnavailable, OrderOutcomeUnknown,
                         OrderRejected, OrderRequest, Quote, TradingDisabled)
from broker.simulated import SimulatedBroker

D = Decimal


class SimulatedConformanceTests(unittest.TestCase):
    def setUp(self):
        self.b = SimulatedBroker()
        self.b.set_quote(Quote('SPY', D('499'), D('501'), '2026-01-05T15:00:00Z'))

    def test_protocol_and_account(self):
        self.assertIsInstance(self.b, BrokerPort)
        self.assertEqual(self.b.get_account().cash, D('100000'))
        self.assertTrue(self.b.get_clock().is_open)

    def test_order_requires_explicit_fill_and_fractional_round_trip(self):
        r = OrderRequest('replay-1', 'SPY', 'buy', D('0.001'))
        order = self.b.submit_order(r)
        self.assertEqual(order.status, 'new')
        self.assertEqual(self.b.get_positions(), ())
        filled = self.b.fill('replay-1', D('0.001'), D('501'))
        self.assertEqual(filled.filled_quantity, D('0.001'))
        self.assertEqual(self.b.get_positions()[0].quantity, D('0.001'))
        self.assertEqual(self.b.get_activities()[0].quantity, D('0.001'))
        self.assertEqual(self.b.get_account().cash, D('99999.499'))

    def test_partial_fills_and_cancel(self):
        self.b.submit_order(OrderRequest('a', 'SPY', 'buy', D('3')))
        self.b.fill('a', D('1'), D('500'))
        self.b.cancel_order('SIM-1')
        o = self.b.get_order_by_client_order_id('a')
        self.assertEqual((o.status, o.filled_quantity), ('canceled', D('1')))
        self.assertEqual(self.b.get_activities()[0].price, D('500'))

    def test_duplicate_client_id_rejected(self):
        r = OrderRequest('a', 'SPY', 'buy', D('1'))
        self.b.submit_order(r)
        with self.assertRaises(OrderRejected):
            self.b.submit_order(r)

    def test_ambiguous_accepted_recovered_without_resubmitting(self):
        self.b.ambiguous_next_submit = True
        with self.assertRaises(OrderOutcomeUnknown):
            self.b.submit_order(OrderRequest('a', 'SPY', 'buy', D('1')))
        self.assertEqual(recover_by_client_order_id(self.b, 'a').status, 'new')
        self.assertEqual(len(self.b.orders), 1)

    def test_order_fill_attribution(self):
        self.b.submit_order(OrderRequest('a', 'SPY', 'buy', D('2')))
        self.b.fill('a', D('0.5'), D('500'))
        self.b.fill('a', D('1.5'), D('501'))
        order, fills = reconcile_order_fills(self.b, 'a')
        self.assertEqual(order.filled_quantity, D('2'))
        self.assertEqual(len(fills), 2)
        self.b.activities.pop()
        from broker.port import BrokerError
        with self.assertRaises(BrokerError):
            reconcile_order_fills(self.b, 'a')

    def test_not_found_is_unknown(self):
        with self.assertRaises(OrderOutcomeUnknown):
            recover_by_client_order_id(self.b, 'missing')

    def test_broker_failure_is_unknown(self):
        self.b.unavailable = True
        with self.assertRaises(OrderOutcomeUnknown):
            recover_by_client_order_id(self.b, 'missing')

    def test_reconciliation_match_and_mismatch(self):
        self.b.submit_order(OrderRequest('a', 'SPY', 'buy', D('1')))
        self.b.fill('a', D('1'), D('501'))
        ok = reconcile_snapshot(self.b, {'SPY': D('1')}, expected_cash=D('99499'))
        self.assertTrue(ok.matched)
        bad = reconcile_snapshot(self.b, {'SPY': D('2')}, expected_cash=D('99498'))
        self.assertFalse(bad.matched)
        self.assertEqual(bad.differences, ('position_mismatch:SPY', 'cash_mismatch'))

    def test_stale_missing_quote_refuses_mark(self):
        b = SimulatedBroker()
        b.positions['SPY'] = (D('1'), D('500'))
        with self.assertRaises(BrokerUnavailable):
            b.get_account()

    def test_request_validation(self):
        for qty in (D('0'), D('-1'), D('NaN'), 0.1):
            with self.subTest(qty=qty), self.assertRaises(ValueError):
                OrderRequest('a', 'SPY', 'buy', qty)


class ReplayBaselineSafetyTests(unittest.TestCase):
    def test_offline_engine_contains_no_dynamic_import_calls(self):
        """Rev.2.5 fingerprint cannot prove modules loaded via dynamic import."""
        root = Path(__file__).resolve().parents[1]
        from core.store import RUNTIME_PACKAGES
        paths = [root / 'main.py']
        for package in RUNTIME_PACKAGES:
            paths.extend((root / package).rglob('*.py'))
        for path in paths:
            tree = ast.parse(path.read_text(encoding='utf-8'))
            for node in ast.walk(tree):
                if not isinstance(node, ast.Call):
                    continue
                fn = node.func
                direct = isinstance(fn, ast.Name) and fn.id == '__import__'
                imported = (isinstance(fn, ast.Attribute) and fn.attr == 'import_module'
                            and isinstance(fn.value, ast.Name) and fn.value.id == 'importlib')
                self.assertFalse(direct or imported, f'Unfingerprinted dynamic import in {path}')


class PaperReadOnlyTests(unittest.TestCase):
    def setUp(self):
        self.calls = []
        self.samples = {
            '/v2/account': dict(id='paper-id', currency='USD', cash='1000.50', equity='1020.50', buying_power='1000.50', status='ACTIVE'),
            '/v2/positions': [dict(symbol='SPY', qty='0.125', avg_entry_price='500', market_value='62.5')],
            '/v2/clock': dict(is_open=False, timestamp='2026-01-04T12:00:00Z', next_open='2026-01-05T14:30:00Z', next_close='2026-01-05T21:00:00Z'),
            '/v2/stocks/SPY/quotes/latest': {'quote': {'bp': 500, 'ap': 501, 't': '2026-01-05T15:00:00Z'}},
            '/v2/orders': [self.sample_order()],
            '/v2/orders:by_client_order_id': self.sample_order(),
            '/v2/account/activities/FILL': [dict(id='fill-1', order_id='order-1', symbol='SPY', side='buy', qty='0.125', price='500', transaction_time='2026-01-05T15:00:00Z')]
        }
        def transport(url):
            self.calls.append(url)
            request = urlparse(url)
            if request.path == '/v2/account/activities/FILL' and 'page_token' in parse_qs(request.query):
                return []
            return self.samples[request.path]
        self.b = AlpacaPaperReadOnly('fake-key', 'fake-secret', transport=transport)

    @staticmethod
    def sample_order():
        return dict(id='order-1', client_order_id='abc', symbol='SPY', side='buy',
                    qty='0.125', filled_qty='0.125', status='filled', filled_avg_price='500')

    def test_port_and_read_endpoints(self):
        self.assertIsInstance(self.b, BrokerPort)
        self.assertEqual(self.b.get_account().cash, D('1000.50'))
        self.assertEqual(self.b.get_positions()[0].quantity, D('0.125'))
        self.assertFalse(self.b.get_clock().is_open)
        self.assertEqual(self.b.get_latest_quote('SPY').ask, D('501'))
        self.assertEqual(self.b.get_orders()[0].status, 'filled')
        self.assertEqual(recover_by_client_order_id(self.b, 'abc').order_id, 'order-1')
        self.assertEqual(len(self.b.get_activities()), 1)
        self.assertEqual(parse_qs(urlparse(self.calls[3]).query), {'feed': ['iex']})
        self.assertTrue(all(url.startswith((PAPER + '/', DATA + '/')) for url in self.calls))

    def test_no_write_available_under_any_request(self):
        with self.assertRaises(TradingDisabled):
            self.b.submit_order(OrderRequest('a', 'SPY', 'buy', D('1')))
        with self.assertRaises(TradingDisabled):
            self.b.cancel_order('order-1')
        self.assertEqual(self.calls, [])

    def test_malformed_quote_fails_closed(self):
        self.samples['/v2/stocks/SPY/quotes/latest'] = {'quote': {'bp': 501, 'ap': 500, 't': 'x'}}
        from broker.market_data import QuoteQualityError
        with self.assertRaises(QuoteQualityError):
            self.b.get_latest_quote('SPY')

    def test_malformed_account_fails_closed(self):
        self.samples['/v2/account']['cash'] = 'NaN'
        with self.assertRaises(BrokerUnavailable):
            self.b.get_account()

    def test_order_history_full_page_refuses_incomplete_snapshot(self):
        self.samples['/v2/orders'] = [self.sample_order()] * 500
        with self.assertRaises(BrokerUnavailable):
            self.b.get_orders()

    def test_activity_duplicates_refused(self):
        self.samples['/v2/account/activities/FILL'] *= 2
        with self.assertRaises(BrokerUnavailable):
            self.b.get_activities()

    def test_missing_creds(self):
        with self.assertRaises(ValueError):
            AlpacaPaperReadOnly('', '', transport=lambda url: {})

    def test_crypto_routing_refused(self):
        with self.assertRaises(ValueError):
            self.b.get_latest_quote('BTC/USD')


if __name__ == '__main__':
    unittest.main()
