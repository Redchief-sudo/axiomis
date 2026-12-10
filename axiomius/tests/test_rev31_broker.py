"""Rev.3.1 broker contract, focused order activities, and transport failure tests.

All network data here is explicitly scripted test evidence, never real market data.
"""
import contextlib
import io
import json
import sys
import unittest
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlparse

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from broker.alpaca_paper import AlpacaPaperReadOnly, PAPER
from broker.integrity import reconcile_order_fills, recover_by_client_order_id
from broker.port import (BrokerAuthenticationError, BrokerError, BrokerFillError,
                         BrokerNotFound, BrokerPort, BrokerUnavailable, OrderOutcomeUnknown,
                         OrderRequest, Quote, TradingDisabled)
from broker.simulated import SimulatedBroker

D = Decimal


def sample_order(*, qty='2', filled='2', status='filled'):
    return dict(id='order-1', client_order_id='c1', symbol='SPY', side='buy',
                qty=qty, filled_qty=filled, status=status, filled_avg_price='500' if filled != '0' else None)


def sample_fill(num, qty='1', order='order-1'):
    return dict(id=f'activity-{num}', order_id=order, symbol='SPY', side='buy',
                qty=qty, price='500', transaction_time='2026-01-05T15:00:00Z')


class ScriptedAlpaca:
    """Strict test transport: captures URLs and returns scripted broker responses."""
    def __init__(self, *, missing=False):
        self.urls = []
        self.missing = missing
        self.pages = [[sample_fill(1), sample_fill(2)]]
        self.responses = {
            '/v2/account': dict(id='paper-id', currency='USD', cash='1000', equity='1000', buying_power='1000', status='ACTIVE'),
            '/v2/positions': [],
            '/v2/clock': dict(is_open=True, timestamp='2026-01-05T15:00:00Z', next_open='2026-01-06T14:30:00Z', next_close='2026-01-05T21:00:00Z'),
            '/v2/stocks/SPY/quotes/latest': {'quote': dict(bp=D('499'), ap=D('501'), t='2026-01-05T15:00:00Z')},
            '/v2/orders': [sample_order()],
        }
        self.broker = AlpacaPaperReadOnly('test-only', 'test-only', transport=self.transport)

    def transport(self, url):
        self.urls.append(url)
        parsed = urlparse(url)
        if parsed.path == '/v2/orders:by_client_order_id':
            if self.missing:
                raise BrokerNotFound('Broker HTTP 404: resource not found')
            return sample_order()
        if parsed.path == '/v2/account/activities/FILL':
            params = parse_qs(parsed.query)
            if params.get('order_id') != ['order-1']:
                raise AssertionError('A call without an order filter would scan lifetime history')
            return self.pages.pop(0) if self.pages else []
        return self.responses[parsed.path]


class SharedBrokerReadContract(unittest.TestCase):
    """Same assertions execute for the simulator and Alpaca response adapter."""
    def make_brokers(self, *, missing=False):
        paper = ScriptedAlpaca(missing=missing)
        sim = SimulatedBroker()
        sim.set_quote(Quote('SPY', D('499'), D('501'), '2026-01-05T15:00:00Z'))
        if not missing:
            sim.submit_order(OrderRequest('c1', 'SPY', 'buy', D('2')))
            sim.fill('c1', D('1'), D('500'))
            sim.fill('c1', D('1'), D('500'))
        return ((sim, None), (paper.broker, paper))

    def test_both_brokers_match_read_contract_and_reconcile_fills(self):
        for broker, scripted in self.make_brokers():
            with self.subTest(broker=broker.venue):
                self.assertIsInstance(broker, BrokerPort)
                self.assertEqual(broker.get_clock().is_open, True)
                self.assertEqual(broker.get_latest_quote('SPY').ask, D('501'))
                self.assertIsInstance(broker.get_account().cash, Decimal)
                order = broker.get_order_by_client_order_id('c1')
                self.assertEqual((order.client_order_id, order.quantity, order.filled_quantity), ('c1', D('2'), D('2')))
                order, fills = reconcile_order_fills(broker, 'c1')
                self.assertEqual(len(fills), 2)
                self.assertEqual(sum((f.quantity for f in fills), D('0')), order.filled_quantity)
                if scripted:
                    self.assertTrue(all('order_id=order-1' in url for url in scripted.urls if '/activities/' in url))

    def test_both_brokers_missing_lookup_is_none_and_recovery_unknown(self):
        for broker, scripted in self.make_brokers(missing=True):
            with self.subTest(broker=broker.venue):
                self.assertIsNone(broker.get_order_by_client_order_id('c1'))
                with self.assertRaises(OrderOutcomeUnknown):
                    recover_by_client_order_id(broker, 'c1')

    def test_both_brokers_reject_empty_filter_and_refuse_unsafe_fills(self):
        for broker, scripted in self.make_brokers():
            with self.subTest(broker=broker.venue):
                with self.assertRaises(ValueError):
                    broker.get_activities(order_id='')
                if scripted:
                    with self.assertRaises(TradingDisabled):
                        broker.submit_order(OrderRequest('c2', 'SPY', 'buy', D('1')))


class AlpacaFocusedHistoryTests(unittest.TestCase):
    def test_many_unrelated_fills_do_not_affect_order_reconciliation(self):
        # The transport deliberately never serves the account-wide activities feed.
        paper = ScriptedAlpaca()
        order, fills = reconcile_order_fills(paper.broker, 'c1')
        self.assertEqual(len(fills), 2)
        fill_urls = [u for u in paper.urls if '/activities/' in u]
        self.assertEqual(len(fill_urls), 2)
        self.assertEqual(parse_qs(urlparse(fill_urls[-1]).query)['page_token'], ['activity-2'])

    def test_exactly_full_page_fetches_next_page(self):
        paper = ScriptedAlpaca()
        paper.pages = [[sample_fill(i) for i in range(100)], []]
        fills = paper.broker.get_activities(order_id='order-1')
        self.assertEqual(len(fills), 100)
        activity_urls = [u for u in paper.urls if '/activities/' in u]
        self.assertEqual(len(activity_urls), 2)
        self.assertEqual(parse_qs(urlparse(activity_urls[1]).query)['page_token'], ['activity-99'])

    def test_duplicate_activity_across_pages_refused(self):
        paper = ScriptedAlpaca()
        paper.pages = [[sample_fill(i) for i in range(100)], [sample_fill(99)]]
        with self.assertRaisesRegex(BrokerUnavailable, 'Duplicate'):
            paper.broker.get_activities(order_id='order-1')

    def test_wrong_order_activity_refused(self):
        paper = ScriptedAlpaca()
        paper.pages = [[sample_fill(1, order='other')]]
        with self.assertRaisesRegex(BrokerUnavailable, 'ignored order_id'):
            paper.broker.get_activities(order_id='order-1')

    def test_broker_fill_error_is_not_order_rejected(self):
        sim = SimulatedBroker(cash=D('0'))
        sim.submit_order(OrderRequest('c1', 'SPY', 'buy', D('1')))
        with self.assertRaises(BrokerFillError):
            sim.fill('c1', D('1'), D('500'))
        self.assertEqual(sim.get_order_by_client_order_id('c1').status, 'new')


class BrokerHTTPClassificationTests(unittest.TestCase):
    def make_response_error(self, code):
        return HTTPError('https://paper-api.alpaca.markets/v2/account', code, 'error', None, io.BytesIO(b'PRIVATE BODY'))

    def test_http_error_code_and_type_preserved_without_body(self):
        b = AlpacaPaperReadOnly('test-only', 'test-only')
        for code, exc_type in ((401, BrokerAuthenticationError), (403, BrokerAuthenticationError),
                               (404, BrokerNotFound), (429, BrokerUnavailable), (500, BrokerUnavailable)):
            with self.subTest(code=code), patch('urllib.request.build_opener') as build:
                build.return_value.open.side_effect = self.make_response_error(code)
                with self.assertRaises(exc_type) as raised:
                    b.get_account()
                self.assertIn(str(code), str(raised.exception))
                self.assertNotIn('PRIVATE BODY', str(raised.exception))

    def test_json_decimal_number_preserves_full_precision(self):
        b = AlpacaPaperReadOnly('test-only', 'test-only')
        data = b'{"id":"a","currency":"USD","cash":0.12345678901234567890123456789,"equity":1.0,"buying_power":1.0,"status":"ACTIVE"}'
        class Response:
            status = 200
            def read(self, n): return data
            def __enter__(self): return self
            def __exit__(self, *args): return False
        with patch('urllib.request.build_opener') as build:
            build.return_value.open.return_value = Response()
            self.assertEqual(b.get_account().cash, D('0.12345678901234567890123456789'))

    def test_invalid_transport_rejected(self):
        with self.assertRaises(TypeError):
            AlpacaPaperReadOnly('test-only', 'test-only', transport=False)


class InspectValidationTests(unittest.TestCase):
    def test_invalid_expectation_values_exit_cleanly(self):
        import tempfile
        from broker import inspect
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / 'expect.json'
            for contents in ('{"SPY": "abc"}', '{"SPY": true}', '{"SPY": "NaN"}', '{"SPY": -1}'):
                with self.subTest(contents=contents):
                    path.write_text(contents, encoding='utf-8')
                    scripted = ScriptedAlpaca()
                    with patch.object(inspect.AlpacaPaperReadOnly, 'from_environment', return_value=scripted.broker), \
                         patch.object(sys, 'argv', ['inspect', '--expected-positions-json', str(path)]), \
                         contextlib.redirect_stderr(io.StringIO()) as err, contextlib.redirect_stdout(io.StringIO()):
                        with self.assertRaises(SystemExit) as raised:
                            inspect.main()
                    self.assertEqual(raised.exception.code, 2)
                    self.assertIn('Broker inspection refused', err.getvalue())

if __name__ == '__main__':
    unittest.main()
