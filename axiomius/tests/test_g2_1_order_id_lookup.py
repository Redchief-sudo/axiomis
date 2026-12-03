"""Deterministic G2-1 fixtures. No test calls Alpaca or uses broker credentials."""
import contextlib
from dataclasses import replace
from datetime import datetime, timezone
from decimal import Decimal
import io
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit

from broker import inspect
from broker.alpaca_paper import AlpacaPaperReadOnly
from broker.integrity import inspect_order_by_id
from broker.port import (BrokerAuthenticationError, BrokerEvidenceError, BrokerNotFound,
                         BrokerPort, BrokerUnavailable, Order, OrderRequest, Quote, TradingDisabled)
from broker.simulated import SimulatedBroker
from order_control.exposure import assess_exposure
from order_control.journal import IntentIntegrityError, IntentJournal


ACCOUNT_ID = 'fixture-account'
ORDER_ID = '12345678-1234-4abc-8abc-0123456789ab'
SUCCESSOR_ID = '22345678-1234-4abc-8abc-0123456789ab'
PREDECESSOR_ID = '32345678-1234-4abc-8abc-0123456789ab'
ORDER_PATH = '/v2/orders/' + ORDER_ID
ACCOUNT_PATH = '/v2/account'


def sample_order(**changes):
    return {
        'id': ORDER_ID, 'client_order_id': 'fixture-client', 'symbol': 'SPY',
        'side': 'buy', 'qty': '2', 'filled_qty': '0', 'filled_avg_price': None,
        'status': 'new', 'type': 'market', 'order_type': 'market', 'time_in_force': 'day',
        'asset_class': 'us_equity', 'order_class': '', 'legs': None, 'notional': None,
        'replaced_by': None, 'replaces': None, **changes,
    }


def sample_account(**changes):
    return {'id': ACCOUNT_ID, 'status': 'ACTIVE', 'currency': 'USD',
            'cash': '1000', 'equity': '1000', 'buying_power': '1000', **changes}


class Response(io.BytesIO):
    status = 200


class AlpacaOrderIdLookupTests(unittest.TestCase):
    def setUp(self):
        self.routes = {ACCOUNT_PATH: sample_account(), ORDER_PATH: sample_order()}
        self.requests = []
        opener = SimpleNamespace(open=self.open)
        transport = patch('urllib.request.build_opener', return_value=opener)
        transport.start()
        self.addCleanup(transport.stop)
        self.broker = AlpacaPaperReadOnly('fixture-key', 'fixture-secret')

    def open(self, request, *, timeout):
        url = urlsplit(request.full_url)
        self.assertEqual((url.scheme, url.netloc), ('https', 'paper-api.alpaca.markets'))
        self.assertEqual(request.get_method(), 'GET')
        self.assertIsNone(request.data)
        self.requests.append((url.path, url.query))
        value = self.routes.get(url.path, 404)
        if isinstance(value, int):
            raise HTTPError(request.full_url, value, 'error', None, io.BytesIO(b'PRIVATE RESPONSE'))
        if isinstance(value, Exception):
            raise value
        if callable(value):
            value = value()
        return Response(value if isinstance(value, bytes) else json.dumps(value).encode())

    def test_direct_lookup_uses_paper_get_and_preserves_exact_decimal(self):
        raw = json.dumps(sample_order(status='partially_filled', filled_qty='decimal-fixture',
                                      filled_avg_price='99.99', replaces=PREDECESSOR_ID))
        qty = '0.12345678901234567890123456789'
        self.routes[ORDER_PATH] = raw.replace('"decimal-fixture"', qty).encode()
        order = self.broker.get_order_by_id(ORDER_ID.upper())
        self.assertIsInstance(self.broker, BrokerPort)
        self.assertEqual(self.requests, [(ORDER_PATH, 'nested=false')])
        self.assertEqual(order.order_id, ORDER_ID)
        self.assertEqual(order.client_order_id, 'fixture-client')
        self.assertEqual(order.filled_quantity, Decimal(qty))
        self.assertEqual(order.filled_avg_price, Decimal('99.99'))
        self.assertEqual(order.replaces_order_id, PREDECESSOR_ID)

    def test_invalid_ids_cannot_request_a_different_route(self):
        for invalid in (None, '', f' {ORDER_ID}', ORDER_ID.replace('-', ''), '../account',
                        ORDER_ID + '?nested=true', ORDER_ID + '/'):
            with self.subTest(order_id=invalid):
                with self.assertRaises(ValueError):
                    self.broker.get_order_by_id(invalid)
        self.assertEqual(self.requests, [])

    def test_shared_inspection_accepts_alpaca_uuid_case_alias(self):
        order = inspect_order_by_id(self.broker, ORDER_ID.upper(), expected_account_id=ACCOUNT_ID)
        self.assertEqual(order.order_id, ORDER_ID)
        self.assertEqual(self.requests, [(ACCOUNT_PATH, ''), (ORDER_PATH, 'nested=false')])

    def test_404_is_inconclusive_and_distinct_from_unavailability_or_auth(self):
        for fault, expected in (
            (404, BrokerNotFound), (401, BrokerAuthenticationError), (403, BrokerAuthenticationError),
            (429, BrokerUnavailable), (503, BrokerUnavailable), (TimeoutError(), BrokerUnavailable),
            (URLError('fixture transport failure'), BrokerUnavailable),
        ):
            with self.subTest(fault=fault):
                self.routes[ORDER_PATH] = fault
                self.requests.clear()
                with self.assertRaises(expected) as error:
                    self.broker.get_order_by_id(ORDER_ID)
                self.assertIs(type(error.exception), expected)
                self.assertNotIn('PRIVATE RESPONSE', str(error.exception))
                self.assertEqual(self.requests, [(ORDER_PATH, 'nested=false')])

    def test_single_order_legacy_type_and_documented_time_in_force(self):
        payload = sample_order(type='limit', time_in_force='ioc', order_class='simple', legs=[])
        del payload['order_type']
        self.routes[ORDER_PATH] = payload
        order = self.broker.get_order_by_id(ORDER_ID)
        self.assertEqual((order.order_type, order.time_in_force), ('limit', 'ioc'))

    def test_refuses_malformed_or_contradictory_order_response(self):
        invalid = (
            ([], 'response'),
            (sample_order(id=SUCCESSOR_ID), 'different order ID'),
            (sample_order(id=None), 'identity'),
            (sample_order(client_order_id=None), 'identity'),
            (sample_order(symbol=' '), 'identity'),
            (sample_order(side='unknown'), 'identity'),
            (sample_order(asset_class='crypto'), 'shape'),
            (sample_order(order_class='bracket'), 'shape'),
            (sample_order(legs=[{'id': SUCCESSOR_ID}]), 'shape'),
            (sample_order(notional='100'), 'shape'),
            (sample_order(type='limit'), 'terms'),
            (sample_order(time_in_force='unknown'), 'terms'),
            (sample_order(status='unknown'), 'status'),
            (sample_order(qty=True), 'quantity'),
            (sample_order(filled_qty='NaN'), 'quantity'),
            (sample_order(filled_qty='3'), 'quantities'),
            (sample_order(status='filled', filled_qty='1'), 'status'),
            (sample_order(status='partially_filled', filled_qty='0'), 'status'),
            (sample_order(status='partially_filled', filled_qty='1'), 'fill price'),
            (sample_order(filled_avg_price='99'), 'fill price'),
        )
        for payload, message in invalid:
            with self.subTest(payload=payload):
                self.routes[ORDER_PATH] = payload
                with self.assertRaisesRegex(BrokerEvidenceError, message):
                    self.broker.get_order_by_id(ORDER_ID)

    def test_malformed_and_ambiguous_wire_json_refused(self):
        for body in (b'{"invalid":', b'{"id":"first","id":"second"}', b'{"qty":NaN}', b'\xff\xff\xff'):
            with self.subTest(body=body):
                self.routes[ORDER_PATH] = body
                with self.assertRaises(BrokerEvidenceError):
                    self.broker.get_order_by_id(ORDER_ID)

    def test_replacement_links_are_validated_and_successor_can_be_invisible(self):
        for changes in ({'status': 'replaced'}, {'replaced_by': SUCCESSOR_ID},
                        {'status': 'replaced', 'replaced_by': ORDER_ID},
                        {'replaces': ORDER_ID}, {'replaces': 'invalid'},
                        {'status': 'replaced', 'replaced_by': SUCCESSOR_ID, 'replaces': SUCCESSOR_ID}):
            with self.subTest(changes=changes):
                self.routes[ORDER_PATH] = sample_order(**changes)
                with self.assertRaises(BrokerEvidenceError):
                    self.broker.get_order_by_id(ORDER_ID)
        self.routes[ORDER_PATH] = sample_order(status='replaced', replaced_by=SUCCESSOR_ID,
                                              replaces=PREDECESSOR_ID)
        self.requests.clear()
        order = self.broker.get_order_by_id(ORDER_ID)
        self.assertEqual((order.replaces_order_id, order.replaced_by_order_id), (PREDECESSOR_ID, SUCCESSOR_ID))
        self.assertEqual(self.requests, [(ORDER_PATH, 'nested=false')])
        with self.assertRaises(BrokerNotFound):
            self.broker.get_order_by_id(order.replaced_by_order_id)

    def test_account_scope_is_verified_before_the_order_request(self):
        for payload in (sample_account(id='other-account'), sample_account(id=None),
                        sample_account(status='INACTIVE'), sample_account(currency='EUR')):
            with self.subTest(payload=payload):
                self.routes[ACCOUNT_PATH] = payload
                self.requests.clear()
                with self.assertRaises(BrokerEvidenceError):
                    inspect_order_by_id(self.broker, ORDER_ID, expected_account_id=ACCOUNT_ID)
                self.assertEqual(self.requests, [(ACCOUNT_PATH, '')])
        self.routes[ACCOUNT_PATH] = 404
        with self.assertRaises(BrokerUnavailable):
            inspect_order_by_id(self.broker, ORDER_ID, expected_account_id=ACCOUNT_ID)

    def test_operator_cli_reports_a_visible_snapshot_without_authority(self):
        self.routes[ORDER_PATH] = sample_order(status='filled', filled_qty='2', filled_avg_price='99')
        args = ['broker.inspect', '--order-id', ORDER_ID, '--expected-account-id', ACCOUNT_ID]
        with patch.object(sys, 'argv', args), \
             patch.object(inspect.AlpacaPaperReadOnly, 'from_environment', return_value=self.broker), \
             contextlib.redirect_stdout(io.StringIO()) as stdout:
            inspect.main()
        result = json.loads(stdout.getvalue())
        self.assertEqual(result['order']['status'], 'filled')
        self.assertEqual(result['finality'], 'UNVERIFIED')
        self.assertFalse(result['dispatch_authorized'])
        self.assertFalse(result['release_authorized'])
        self.assertEqual(self.requests, [(ACCOUNT_PATH, ''), (ORDER_PATH, 'nested=false')])

    def test_operator_cli_404_reports_unknown_and_requires_account_binding(self):
        self.routes[ORDER_PATH] = 404
        for extra, message in (([], 'requires'), (['--expected-account-id', ACCOUNT_ID], 'remains unknown')):
            with self.subTest(extra=extra):
                args = ['broker.inspect', '--order-id', ORDER_ID, *extra]
                with patch.object(sys, 'argv', args), \
                     patch.object(inspect.AlpacaPaperReadOnly, 'from_environment', return_value=self.broker) as factory, \
                     contextlib.redirect_stderr(io.StringIO()) as stderr, \
                     contextlib.redirect_stdout(io.StringIO()) as stdout:
                    with self.assertRaises(SystemExit) as error:
                        inspect.main()
                self.assertEqual(error.exception.code, 2)
                self.assertIn(message, stderr.getvalue())
                self.assertEqual(stdout.getvalue(), '')
                self.assertEqual(factory.call_count, int(bool(extra)))

    def test_404_retains_unknown_state_and_full_obligation_across_restart(self):
        self.routes.update({
            ORDER_PATH: 404,
            '/v2/orders': [],
            '/v2/positions': [],
            '/v2/clock': lambda: {
                'is_open': True, 'timestamp': datetime.now(timezone.utc).isoformat(),
                'next_open': '2026-01-06T14:30:00Z', 'next_close': '2026-01-05T21:00:00Z',
            },
        })
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'fixture.sqlite'
            binding = {'venue': self.broker.venue, 'account_id': ACCOUNT_ID}
            with IntentJournal(path, **binding) as journal:
                client_id = journal.new_client_order_id()
                journal.prepare(OrderRequest(client_id, 'SPY', 'buy', Decimal('2.5')))
                journal.mark_external_outcome_unknown(client_id, evidence_reference='fixture timeout')
                original = journal.get(client_id)
                events = journal.events(client_id)
                before = assess_exposure(journal, self.broker)
                with self.assertRaises(BrokerNotFound):
                    inspect_order_by_id(self.broker, ORDER_ID, expected_account_id=ACCOUNT_ID)
                with self.assertRaises(IntentIntegrityError):
                    journal.reconcile_observed(self.broker, client_id)
                self.assertEqual(journal.events(client_id), events)
            with IntentJournal(path, **binding) as journal:
                after = assess_exposure(journal, self.broker)
                self.assertEqual(journal.get(client_id), original)
                self.assertEqual(journal.get(client_id).status, 'OUTCOME_UNKNOWN')
                self.assertEqual(journal.events(client_id), events)
                self.assertEqual(after, before)
                self.assertEqual(after.journal_potential_buy_shares, (('SPY', Decimal('2.5')),))
                self.assertIn(client_id, after.uncertain_client_ids)
                self.assertFalse(after.dispatch_authorized)
        with self.assertRaises(TradingDisabled):
            self.broker.cancel_order(ORDER_ID)
        with self.assertRaises(TradingDisabled):
            self.broker.submit_order(OrderRequest('fixture-only', 'SPY', 'buy', Decimal('1')))


class UnvalidatedLookupBroker(SimulatedBroker):
    """A conforming test port that can return inconsistent lookup responses."""

    def __init__(self, response: Order):
        super().__init__()
        self.response = response

    def get_order_by_id(self, order_id: str) -> Order:
        return self.response


class BrokerNeutralOrderIdLookupTests(unittest.TestCase):
    def setUp(self):
        self.order = Order('Broker-Order-X', 'fixture-client', 'SPY', 'buy', Decimal('2.5'),
                           Decimal('0'), 'new', None, order_type='market', time_in_force='day')
        self.broker = UnvalidatedLookupBroker(self.order)

    def test_shared_inspection_refuses_unvalidated_orders_and_retains_obligations(self):
        self.assertIsInstance(self.broker, BrokerPort)
        inconsistent = (
            (replace(self.order, order_id='Broker-Order-Y'), 'different order ID'),
            (replace(self.order, order_id='broker-order-x'), 'different order ID'),
            (replace(self.order, status='unknown'), 'status'),
            (replace(self.order, status='filled', filled_quantity=Decimal('1'),
                     filled_avg_price=Decimal('100')), 'contradicts filled quantity'),
            (replace(self.order, status='replaced', replaced_by_order_id=self.order.order_id),
             'replacement link'),
        )
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'fixture.sqlite'
            binding = {'venue': self.broker.venue, 'account_id': 'SIM-ACCOUNT'}
            with IntentJournal(path, **binding) as journal:
                client_id = journal.new_client_order_id()
                journal.prepare(OrderRequest(client_id, 'SPY', 'buy', Decimal('2.5')))
                original = journal.mark_external_outcome_unknown(client_id, evidence_reference='fixture timeout')
                events = journal.events(client_id)
                before = assess_exposure(journal, self.broker)
                with patch.object(self.broker, 'submit_order', side_effect=AssertionError('dispatch')) as submit, \
                     patch.object(self.broker, 'cancel_order', side_effect=AssertionError('cancel')) as cancel:
                    for response, message in inconsistent:
                        with self.subTest(response=response):
                            self.broker.response = response
                            with self.assertRaisesRegex(BrokerEvidenceError, message):
                                inspect_order_by_id(self.broker, self.order.order_id,
                                                    expected_account_id='SIM-ACCOUNT')
                    submit.assert_not_called()
                    cancel.assert_not_called()
                self.assertEqual(journal.get(client_id), original)
                self.assertEqual(journal.events(client_id), events)
            with IntentJournal(path, **binding) as reopened:
                self.assertEqual(reopened.get(client_id), original)
                self.assertEqual(original.status, 'OUTCOME_UNKNOWN')
                self.assertEqual(reopened.events(client_id), events)
                after = assess_exposure(reopened, self.broker)
                self.assertEqual(after, before)
                self.assertEqual(after.journal_potential_buy_shares, (('SPY', Decimal('2.5')),))
                self.assertFalse(after.dispatch_authorized)

    def test_shared_inspection_accepts_valid_unvalidated_order(self):
        result = inspect_order_by_id(self.broker, self.order.order_id, expected_account_id='SIM-ACCOUNT')
        self.assertIs(result, self.order)

    def test_uuid_case_alias_cannot_hide_contradictory_replacement_links(self):
        order = replace(self.order, order_id=ORDER_ID, status='replaced')
        for response in (replace(order, replaced_by_order_id=ORDER_ID.upper()),
                         replace(order, replaced_by_order_id=SUCCESSOR_ID,
                                 replaces_order_id=SUCCESSOR_ID.upper())):
            with self.subTest(response=response):
                self.broker.response = response
                with self.assertRaisesRegex(BrokerEvidenceError, 'replacement link'):
                    inspect_order_by_id(self.broker, ORDER_ID, expected_account_id='SIM-ACCOUNT')


class SimulatedOrderIdLookupTests(unittest.TestCase):
    def test_lookup_distinguishes_broker_id_from_client_id_and_has_no_side_effects(self):
        broker = SimulatedBroker()
        broker.set_quote(Quote('SPY', Decimal('99'), Decimal('101'), '2026-01-05T15:00:00Z'))
        request = OrderRequest('fixture-client', 'SPY', 'buy', Decimal('1'))
        order = broker.submit_order(request)
        broker.orders[request.client_order_id] = replace(order, replaces_order_id='SIM-OLD')
        broker.fill(request.client_order_id, Decimal('0.5'), Decimal('100'))
        broker.cancel_order(order.order_id)
        original = (broker.get_account(), broker.get_orders(), broker.get_activities())
        result = inspect_order_by_id(broker, order.order_id, expected_account_id='SIM-ACCOUNT')
        self.assertEqual(result.status, 'canceled')
        self.assertEqual(result.replaces_order_id, 'SIM-OLD')
        self.assertEqual(result.filled_quantity, Decimal('0.5'))
        with self.assertRaises(BrokerNotFound):
            broker.get_order_by_id(request.client_order_id)
        self.assertEqual((broker.get_account(), broker.get_orders(), broker.get_activities()), original)

    def test_duplicate_identity_and_outage_are_refused(self):
        broker = SimulatedBroker()
        self.assertIsInstance(broker, BrokerPort)
        order = broker.submit_order(OrderRequest('fixture-client', 'SPY', 'buy', Decimal('1')))
        broker.orders['different-client'] = replace(order, client_order_id='different-client')
        with self.assertRaises(BrokerEvidenceError):
            broker.get_order_by_id(order.order_id)
        broker.unavailable = True
        with self.assertRaises(BrokerUnavailable):
            broker.get_order_by_id(order.order_id)


if __name__ == '__main__':
    unittest.main()
