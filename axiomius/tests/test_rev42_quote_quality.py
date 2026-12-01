"""Rev.4.2: fail-closed classification of observed and adversarial quote shapes."""
import contextlib
import io
import sys
import unittest
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from broker.alpaca_paper import AlpacaPaperReadOnly
from broker.market_data import QuoteQualityError, checked_quote, validate_quote
from broker.market_inspect import main as inspect_main
from broker.port import BrokerError, Quote, TradingDisabled

AT = '2026-11-17T21:00:05.078913366Z'
NOW = datetime(2026, 11, 17, 21, 0, 6, tzinfo=timezone.utc)
D = Decimal


class QuoteQualityTests(unittest.TestCase):
    def client(self, payload):
        return AlpacaPaperReadOnly('test-key', 'test-secret', transport=lambda _: payload)

    def assert_quality(self, code, callback):
        with self.assertRaises(QuoteQualityError) as got:
            callback()
        self.assertEqual(got.exception.code, code)
        self.assertEqual(str(got.exception), code)
        self.assertIsInstance(got.exception, BrokerError)

    def test_real_observed_one_sided_iex_shape_refused(self):
        # Fields are from the user's authenticated read-only observation, not fabricated fills.
        payload = {'symbol': 'AAPL', 'quote': {'bp': D('335.01'), 'ap': 0, 'bs': 40,
                                               'as': 0, 't': AT}}
        self.assert_quality('INCOMPLETE_QUOTE', lambda: self.client(payload).get_verified_quote(
            'AAPL', as_of=NOW, max_age=timedelta(seconds=120)))

    def test_missing_side_but_valid_bid_is_incomplete(self):
        self.assert_quality('INCOMPLETE_QUOTE', lambda: self.client(
            {'quote': {'bp': 335, 't': AT}}).get_latest_quote('AAPL'))

    def test_positive_two_sided_quote_preserves_decimal(self):
        data = {'quote': {'bp': D('335.012345678901234567890'),
                          'ap': D('335.112345678901234567890'), 't': AT}}
        q = self.client(data).get_verified_quote('AAPL', as_of=NOW,
                                                 max_age=timedelta(seconds=120))
        self.assertEqual(q.bid, D('335.012345678901234567890'))
        self.assertEqual(q.ask, D('335.112345678901234567890'))

    def test_stale_only_when_structurally_valid(self):
        q = Quote('AAPL', D('335'), D('336'), AT)
        self.assert_quality('STALE_QUOTE', lambda: validate_quote(
            q, as_of=NOW + timedelta(minutes=3), max_age=timedelta(seconds=120)))
        self.assert_quality('INCOMPLETE_QUOTE', lambda: validate_quote(
            Quote('AAPL', D('335'), D('0'), AT), as_of=NOW + timedelta(minutes=3),
            max_age=timedelta(seconds=120)))

    def test_future_dated_quote(self):
        q = Quote('AAPL', D('335'), D('336'), AT)
        self.assert_quality('FUTURE_DATED_QUOTE', lambda: validate_quote(
            q, as_of=NOW - timedelta(seconds=15), max_age=timedelta(seconds=120)))

    def test_crossed_and_invalid_values(self):
        for values, code in (((336, 335), 'CROSSED_QUOTE'),
                             ((-1, 335), 'MALFORMED_QUOTE'),
                             (('NaN', 335), 'MALFORMED_QUOTE'),
                             ((True, 335), 'MALFORMED_QUOTE'),
                             ((float('inf'), 335), 'MALFORMED_QUOTE')):
            with self.subTest(values=values):
                self.assert_quality(code, lambda: checked_quote('AAPL', *values, AT))

    def test_timestamp_malformed_refused_without_raw_payload(self):
        self.assert_quality('MALFORMED_QUOTE', lambda: checked_quote('AAPL', 335, 336, 'invalid'))
        self.assert_quality('MALFORMED_QUOTE', lambda: self.client({'quote': 'not-an-object'}).get_latest_quote('AAPL'))

    def test_inspection_cli_exits_two_with_stable_reason(self):
        class Scripted:
            def get_stock_bars(self, *args, **kwargs): return ()
            def get_verified_quote(self, *args, **kwargs):
                raise QuoteQualityError('INCOMPLETE_QUOTE')
        err = io.StringIO()
        with patch('broker.market_inspect.AlpacaPaperReadOnly.from_environment', return_value=Scripted()):
            with contextlib.redirect_stderr(err):
                with self.assertRaises(SystemExit) as outcome:
                    inspect_main(['--symbol', 'AAPL', '--start', '2026-11-13T14:30:00Z',
                                  '--end', '2026-11-13T21:00:00Z', '--quote-max-age-seconds', '120'])
        self.assertEqual(outcome.exception.code, 2)
        self.assertIn('INCOMPLETE_QUOTE', err.getvalue())
        self.assertNotIn('335.01', err.getvalue())

    def test_no_execution_writes_enabled(self):
        client = self.client({'quote': {'bp': 1, 'ap': 2, 't': AT}})
        with self.assertRaises(TradingDisabled): client.submit_order(None)
        with self.assertRaises(TradingDisabled): client.cancel_order('any')


if __name__ == '__main__':
    unittest.main()
