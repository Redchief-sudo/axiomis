"""Rev.4.1 production-path market-data and broker-state regression tests."""
import sys
import unittest
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from urllib.parse import urlparse, parse_qs

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from broker.alpaca_paper import AlpacaPaperReadOnly, DATA
from broker.market_data import QuoteQualityError, broker_time, parse_stock_bar, validate_quote
from broker.port import Account, BrokerError, BrokerUnavailable, Position, Quote, TradingDisabled
from broker.state_validation import verified_broker_state

D = Decimal
START = '2026-01-05T14:30:00Z'
END = '2026-01-05T15:30:00Z'


def bar(t, **patch):
    result = dict(t=t, o='100.01', h='101.00', l='99.90', c='100.50', v='1820', n=7, vw='100.123456789123')
    result.update(patch)
    return result


class MarketTests(unittest.TestCase):
    def client(self, transport):
        return AlpacaPaperReadOnly('test-only', 'test-only', transport=transport)

    def test_nanosecond_rfc3339_offset(self):
        a = broker_time('2026-01-05T14:30:00.123456789Z')
        b = broker_time('2026-01-05T09:30:00.123456-05:00')
        self.assertEqual(a, b)
        for bad in ('2026-01-05T14:30:00', '2026-02-30T12:00:00Z', None, 'tomorrow'):
            with self.subTest(bad=bad), self.assertRaises(BrokerUnavailable):
                broker_time(bad)

    def test_bars_paginate_by_token_and_preserve_decimal(self):
        calls = []
        def transport(url):
            parts = urlparse(url)
            self.assertEqual(parts.netloc, 'data.alpaca.markets')
            self.assertEqual(parts.path, '/v2/stocks/SPY/bars')
            params = parse_qs(parts.query)
            calls.append(params)
            return ({'bars': [bar('2026-01-05T14:31:00Z')], 'next_page_token': 'NEXT'}
                    if 'page_token' not in params else
                    {'bars': [bar('2026-01-05T14:32:00Z')], 'next_page_token': None})
        result = self.client(transport).get_stock_bars('SPY', start=START, end=END)
        self.assertEqual(len(result), 2)
        self.assertEqual(result[0].vwap, D('100.123456789123'))
        self.assertEqual(calls[1]['page_token'], ['NEXT'])
        self.assertEqual(calls[0]['feed'], ['iex'])
        self.assertEqual(calls[0]['sort'], ['asc'])

    def test_repeated_or_empty_continuation_refused(self):
        for response in (
            {'bars': [bar('2026-01-05T14:31:00Z')], 'next_page_token': 'SAME'},
            {'bars': [], 'next_page_token': 'SAME'},
        ):
            calls = 0
            def transport(url):
                nonlocal calls
                calls += 1
                return response
            with self.assertRaises(BrokerUnavailable):
                self.client(transport).get_stock_bars('SPY', start=START, end=END)
            self.assertLessEqual(calls, 3)

    def test_out_of_order_duplicate_outside_range_and_bad_ohlc(self):
        cases = [
            [bar('2026-01-05T14:32:00Z'), bar('2026-01-05T14:31:00Z')],
            [bar('2026-01-05T14:31:00Z'), bar('2026-01-05T14:31:00Z')],
            [bar('2026-01-05T15:30:01Z')],
            [bar('2026-01-05T14:31:00Z', h='99')],
            [bar('2026-01-05T14:31:00Z', v='NaN')],
            [bar('2026-01-05T14:31:00Z', n=True)],
            [bar('2026-01-05T14:31:00Z', o=100.01)],
        ]
        for rows in cases:
            with self.subTest(rows=rows), self.assertRaises(BrokerUnavailable):
                self.client(lambda u: {'bars': rows, 'next_page_token': None}).get_stock_bars('SPY', start=START, end=END)

    def test_page_limit_not_silently_truncated(self):
        with self.assertRaisesRegex(BrokerUnavailable, 'safety bound'):
            self.client(lambda u: {'bars': [bar('2026-01-05T14:31:00Z')], 'next_page_token': 'NEXT'}).get_stock_bars(
                'SPY', start=START, end=END, max_pages=1)

    def test_invalid_requests_rejected_before_network(self):
        b = self.client(lambda u: self.fail('Network must not be invoked'))
        for kwargs in (
            dict(symbol='BTC/USD', start=START, end=END),
            dict(symbol='spy', start=START, end=END),
            dict(symbol='SPY', start=END, end=START),
            dict(symbol='SPY', start=START, end=END, timeframe='1Week'),
            dict(symbol='SPY', start=START, end=END, max_pages=True),
        ):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                b.get_stock_bars(**kwargs)

    def test_fresh_and_stale_quotes(self):
        now = datetime(2026, 1, 5, 14, 30, tzinfo=timezone.utc)
        good = Quote('SPY', D('100'), D('100.02'), '2026-01-05T14:29:59.999999999Z')
        self.assertIs(validate_quote(good, as_of=now, max_age=timedelta(seconds=1)), good)
        for q in (
            Quote('SPY', D('100'), D('101'), '2026-01-05T14:29:50Z'),
            Quote('SPY', D('100'), D('101'), '2026-01-05T14:30:05Z'),
            Quote('SPY', D('102'), D('101'), '2026-01-05T14:30:00Z'),
            Quote('SPY', D('0'), D('101'), '2026-01-05T14:30:00Z'),
        ):
            with self.subTest(quote=q), self.assertRaises(QuoteQualityError):
                validate_quote(q, as_of=now, max_age=timedelta(seconds=1))

    def test_read_only_boundary(self):
        client = self.client(lambda u: self.fail('No HTTP request permitted'))
        with self.assertRaises(TradingDisabled):
            client.submit_order(None)
        with self.assertRaises(TradingDisabled):
            client.cancel_order('id')


class StateTests(unittest.TestCase):
    def account(self, cash='1000'):
        return Account('paper-account', 'USD', D(cash), D('1000'), D('1000'), 'ACTIVE')

    def test_stable_quiet_state(self):
        class Broker:
            def get_account(inner): return self.account()
            def get_positions(inner): return (Position('SPY', D('1'), D('400'), D('500')),)
        snap = verified_broker_state(Broker())
        self.assertEqual(snap.positions[0].quantity, D('1'))

    def test_changing_cash_rejected(self):
        amounts = iter(('1000', '999'))
        class Broker:
            def get_account(inner): return self.account(next(amounts))
            def get_positions(inner): return ()
        with self.assertRaises(BrokerError):
            verified_broker_state(Broker())

    def test_changing_position_rejected(self):
        positions = iter(((), (Position('SPY', D('1'), D('400'), D('500')),)))
        class Broker:
            def get_account(inner): return self.account()
            def get_positions(inner): return next(positions)
        with self.assertRaises(BrokerError):
            verified_broker_state(Broker())

    def test_duplicate_or_negative_positions_rejected(self):
        for positions in (
            (Position('SPY', D('1'), D('400'), D('500')),)*2,
            (Position('SPY', D('-1'), D('400'), D('-500')),),
        ):
            class Broker:
                def get_account(inner): return self.account()
                def get_positions(inner): return positions
            with self.assertRaises(BrokerError):
                verified_broker_state(Broker())


if __name__ == '__main__':
    unittest.main()
