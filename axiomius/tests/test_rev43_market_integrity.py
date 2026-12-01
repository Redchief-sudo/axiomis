"""Rev.4.3: API-boundary, state-stability and quote-eligibility regressions.

All network-facing cases use explicitly scripted responses, not live broker evidence.
"""
import contextlib
import io
import json
import sys
import unittest
from datetime import datetime, timedelta, timezone
from decimal import Decimal as D
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlparse

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from broker.alpaca_paper import AlpacaPaperReadOnly
from broker.market_data import (QuoteQualityError, QuoteSizeEvidence, checked_quote,
                                validate_clock_alignment, validate_execution_quote)
from broker.market_inspect import main as cli
from broker.port import Account, BrokerError, BrokerUnavailable, Position, Quote, TradingDisabled
from broker.state_validation import verified_broker_state

START = '2026-01-05T15:00:00Z'
END = '2026-01-05T15:30:00Z'
NOW = datetime(2026, 1, 5, 15, 30, 1, tzinfo=timezone.utc)


def bar(t):
    return {'t': t, 'o': '100', 'h': '101', 'l': '99', 'c': '100', 'v': '10', 'n': 1, 'vw': '100'}


def account(cash='1000', equity='1000', buying_power='1000', account_id='PAPER-ID'):
    return Account(account_id, 'USD', D(cash), D(equity), D(buying_power), 'ACTIVE')


class BoundaryTests(unittest.TestCase):
    def client(self, transport):
        return AlpacaPaperReadOnly('scripted-key', 'scripted-secret', transport=transport)

    def test_end_inclusive_and_after_end_refused(self):
        out = self.client(lambda _: {'bars': [bar(END)], 'next_page_token': None}).get_stock_bars(
            'SPY', start=START, end=END)
        self.assertEqual(out[0].timestamp, END)
        with self.assertRaisesRegex(BrokerUnavailable, 'interval'):
            self.client(lambda _: {'bars': [bar('2026-01-05T15:30:00.000000001Z')],
                                   'next_page_token': None}).get_stock_bars('SPY', start=START, end=END)

    def test_inclusive_end_on_later_page(self):
        def transport(url):
            token = parse_qs(urlparse(url).query).get('page_token')
            return ({'bars': [bar(START)], 'next_page_token': 'T'} if not token
                    else {'bars': [bar(END)], 'next_page_token': None})
        self.assertEqual(len(self.client(transport).get_stock_bars('SPY', start=START, end=END)), 2)

    def test_empty_null_or_list_response(self):
        for rows in (None, []):
            with self.subTest(rows=rows):
                data = self.client(lambda _: {'bars': rows, 'next_page_token': None}).get_stock_bars(
                    'SPY', start=START, end=END)
                self.assertEqual(data, ())
        with self.assertRaisesRegex(BrokerUnavailable, 'missing bars field'):
            self.client(lambda _: {'next_page_token': None}).get_stock_bars('SPY', start=START, end=END)

    def test_page_size_validation_and_parameter(self):
        seen = []
        def transport(url):
            seen.append(parse_qs(urlparse(url).query))
            return {'bars': [], 'next_page_token': None}
        self.client(transport).get_stock_bars('SPY', start=START, end=END, page_size=10000)
        self.assertEqual(seen[0]['limit'], ['10000'])
        for size in (0, 10001, True, D('1000')):
            with self.subTest(size=size), self.assertRaises(ValueError):
                self.client(lambda _: self.fail('network request before validation')).get_stock_bars(
                    'SPY', start=START, end=END, page_size=size)


class StableInventoryTests(unittest.TestCase):
    def broker(self, accounts, positions):
        class Script:
            def __init__(self):
                self.accounts = iter(accounts)
                self.positions = iter(positions)
            def get_account(self): return next(self.accounts)
            def get_positions(self): return next(self.positions)
        return Script()

    def test_mark_changes_and_reordering_accepted(self):
        first = (Position('SPY', D('1'), D('99'), D('100')),
                 Position('AAPL', D('2'), D('80'), D('160')))
        second = (Position('AAPL', D('2'), D('80'), D('163')),
                  Position('SPY', D('1'), D('99'), D('102')))
        result = verified_broker_state(self.broker(
            [account(equity='1260'), account(equity='1265', buying_power='999')], [first, second]))
        self.assertEqual([p.symbol for p in result.positions], ['AAPL', 'SPY'])
        self.assertEqual(result.account.equity, D('1265'))

    def test_cash_or_quantity_or_identity_change_refused(self):
        holding = (Position('SPY', D('1'), D('99'), D('100')),)
        changed = (Position('SPY', D('2'), D('99'), D('200')),)
        cases = (([account(), account(cash='999')], [holding, holding]),
                 ([account(), account(account_id='OTHER')], [holding, holding]),
                 ([account(), account()], [holding, changed]))
        for a, p in cases:
            with self.subTest(a=a, p=p), self.assertRaises(BrokerError):
                verified_broker_state(self.broker(a, p))

    def test_invalid_second_snapshot_not_ignored(self):
        valid = (Position('SPY', D('1'), D('99'), D('100')),)
        invalid = (Position('SPY', D('1'), D('99'), D('NaN')),)
        with self.assertRaises(BrokerError):
            verified_broker_state(self.broker([account(), account()], [valid, invalid]))


class ExecutionQuoteTests(unittest.TestCase):
    def quote(self, *, bid='100', ask='100.05', bid_size='100', ask_size='100'):
        return checked_quote('SPY', bid, ask, '2026-01-05T15:30:00Z',
                             bid_size=bid_size, ask_size=ask_size)

    def check(self, quote, **overrides):
        policy = dict(feed='iex', size_evidence=QuoteSizeEvidence(
            'iex', 'SPY', 'SHARES', '2026-01-05T15:00:00Z', 'test-fixture',
            'synthetic unit assumption for test only', valid_until='2026-01-20T00:00:00Z'), as_of=NOW,
            max_age=timedelta(seconds=3), required_bid_shares=D('5'),
            required_ask_shares=D('5'), max_spread_bps=D('10'))
        policy.update(overrides)
        return validate_execution_quote(quote, **policy)

    def test_valid_sized_spread_and_exact_decimal(self):
        q = self.quote()
        self.assertIs(self.check(q), q)
        self.assertEqual(q.bid_size, D('100'))

    def test_zero_size_or_absent_sizes_refused(self):
        for quote in (self.quote(ask_size='0'), self.quote(bid_size='0'),
                      self.quote(bid_size=None), self.quote(ask_size=None)):
            with self.subTest(quote=quote), self.assertRaises(QuoteQualityError) as outcome:
                self.check(quote)
            self.assertEqual(outcome.exception.code, 'INCOMPLETE_QUOTE')

    def test_small_size_refused(self):
        for q in (self.quote(bid_size='4'), self.quote(ask_size='4')):
            with self.assertRaises(QuoteQualityError) as outcome:
                self.check(q)
            self.assertEqual(outcome.exception.code, 'INSUFFICIENT_QUOTE_SIZE')

    def test_wide_spread_refused(self):
        with self.assertRaises(QuoteQualityError) as outcome:
            self.check(self.quote(ask='900'))
        self.assertEqual(outcome.exception.code, 'EXCESSIVE_SPREAD')

    def test_policy_explicit_and_invalid_sizes_malformed(self):
        for value in (D('0'), D('-1'), D('NaN'), 1, 1.5):
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.check(self.quote(), required_bid_shares=value)
        for size in (-1, True, 'NaN', 1.5):
            with self.subTest(size=size), self.assertRaises(QuoteQualityError):
                self.quote(ask_size=size)

    def test_quality_is_not_unavailable(self):
        self.assertFalse(issubclass(QuoteQualityError, BrokerUnavailable))
        self.assertTrue(issubclass(QuoteQualityError, BrokerError))

    def test_clock_alignment_and_failure(self):
        self.assertEqual(validate_clock_alignment(local_time=NOW, broker_timestamp=END,
                                                 max_skew=timedelta(seconds=2)),
                         datetime(2026, 1, 5, 15, 30, tzinfo=timezone.utc))
        with self.assertRaises(QuoteQualityError) as outcome:
            validate_clock_alignment(local_time=NOW + timedelta(seconds=10),
                                     broker_timestamp=END, max_skew=timedelta(seconds=2))
        self.assertEqual(outcome.exception.code, 'CLOCK_SKEW')


class InspectionTests(unittest.TestCase):
    ARGS = ['--symbol', 'AAPL', '--start', START, '--end', END,
            '--quote-max-age-seconds', '120']

    def test_quote_refusal_retains_historical_diagnostics_exit_2(self):
        class Scripted:
            def get_stock_bars(self, *args, **kwargs): return (type('Bar', (), {'timestamp': START})(),)
            def get_verified_quote(self, *args, **kwargs):
                raise QuoteQualityError('INCOMPLETE_QUOTE')
        out, err = io.StringIO(), io.StringIO()
        with patch('broker.market_inspect.AlpacaPaperReadOnly.from_environment', return_value=Scripted()):
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                with self.assertRaises(SystemExit) as ex:
                    cli(self.ARGS)
        self.assertEqual(ex.exception.code, 2)
        result = json.loads(out.getvalue())
        self.assertEqual(result['bar_count'], 1)
        self.assertEqual(result['overall_status'], 'REFUSED')
        self.assertEqual(result['quote_quality']['reason'], 'INCOMPLETE_QUOTE')
        self.assertIn('INCOMPLETE_QUOTE', err.getvalue())

    def test_invalid_cli_policy_refused_before_network(self):
        out, err = io.StringIO(), io.StringIO()
        with patch('broker.market_inspect.AlpacaPaperReadOnly.from_environment', side_effect=AssertionError('called')):
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                with self.assertRaises(SystemExit) as ex:
                    cli(self.ARGS + ['--max-spread-bps', '10'])
        self.assertEqual(ex.exception.code, 2)
        self.assertIn('requires both share limits', err.getvalue())

    def test_broker_adapter_still_read_only(self):
        b = AlpacaPaperReadOnly('test', 'test', transport=lambda _: self.fail('write requested'))
        with self.assertRaises(TradingDisabled): b.submit_order(None)
        with self.assertRaises(TradingDisabled): b.cancel_order('X')


if __name__ == '__main__':
    unittest.main()
