"""Rev.4.4 synthetic-only unit safety and CLI contract regressions."""
import contextlib
from datetime import datetime, timedelta, timezone
from decimal import Decimal as D
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from broker.market_data import (QuoteQualityError, QuoteSizeEvidence, checked_quote,
                                quote_size_shares, validate_execution_quote)
from broker.market_inspect import main as cli

NOW = datetime(2026, 11, 18, 18, 0, tzinfo=timezone.utc)
TS = '2026-11-18T17:59:59Z'


def evidence(*, feed='iex', symbol='AAPL', unit='SHARES', factor=None, verified_at='2026-11-18T17:00:00Z'):
    return QuoteSizeEvidence(feed, symbol, unit, verified_at, 'synthetic-test-operator',
                             'SYNTHETIC TEST EVIDENCE: NOT REAL ALPACA CONFIRMATION', factor,
                             '2026-11-30T00:00:00Z')


def quote(bid_size='40', ask_size='50'):
    return checked_quote('AAPL', '100', '100.01', TS, bid_size=bid_size, ask_size=ask_size)


def check(q, e, *, feed='iex', bid=D('40'), ask=D('50')):
    return validate_execution_quote(q, feed=feed, size_evidence=e, as_of=NOW,
                                    max_age=timedelta(seconds=120), required_bid_shares=bid,
                                    required_ask_shares=ask, max_spread_bps=D('10'))


class UnitEvidenceTests(unittest.TestCase):
    def assert_reason(self, reason, function):
        with self.assertRaises(QuoteQualityError) as caught:
            function()
        self.assertEqual(caught.exception.code, reason)

    def test_unknown_feed_unit_cannot_approve_any_size(self):
        self.assert_reason('QUOTE_SIZE_UNIT_UNVERIFIED', lambda: check(quote('100000', '100000'), None))

    def test_raw_sizes_as_shares_without_unverified_multiplier(self):
        q = quote()
        self.assertEqual(quote_size_shares(q, feed='iex', evidence=evidence(), as_of=NOW), (D('40'), D('50')))
        self.assertIs(check(q, evidence()), q)
        self.assert_reason('INSUFFICIENT_QUOTE_SIZE', lambda: check(q, evidence(), bid=D('41')))

    def test_round_lot_multiplier_is_explicit_and_symbol_scoped(self):
        q = quote()
        e = evidence(unit='ROUND_LOTS', factor=D('100'))  # Synthetic test-only assumption.
        self.assertEqual(quote_size_shares(q, feed='iex', evidence=e, as_of=NOW), (D('4000'), D('5000')))
        self.assertIs(check(q, e, bid=D('4000'), ask=D('5000')), q)
        self.assert_reason('INSUFFICIENT_QUOTE_SIZE', lambda: check(q, e, ask=D('5001')))
        self.assert_reason('QUOTE_SIZE_UNIT_UNVERIFIED', lambda: check(q, e, feed='sip'))
        self.assert_reason('QUOTE_SIZE_UNIT_UNVERIFIED', lambda: check(
            checked_quote('SPY', '100', '100.01', TS, bid_size='40', ask_size='50'), e))

    def test_evidence_invalid_inputs_rejected(self):
        bad = [dict(unit='RAW'), dict(feed='unknown'), dict(symbol=''),
               dict(unit='ROUND_LOTS', factor=None), dict(unit='ROUND_LOTS', factor=D('0')),
               dict(unit='ROUND_LOTS', factor=D('NaN')), dict(factor=D('100'))]
        for kw in bad:
            with self.subTest(kw=kw), self.assertRaises((ValueError, TypeError)):
                evidence(**kw)
        for field in ('verified_by', 'source_reference'):
            kw = dict(feed='iex', symbol='AAPL', unit='SHARES', verified_at=TS,
                      verified_by='tester', source_reference='synthetic', valid_until='2026-11-30T00:00:00Z')
            kw[field] = ''
            with self.assertRaises(ValueError):
                QuoteSizeEvidence(**kw)

    def test_future_attestation_not_usable(self):
        self.assert_reason('QUOTE_SIZE_UNIT_UNVERIFIED', lambda: check(
            quote(), evidence(verified_at='2026-11-19T17:00:00Z')))

    def test_zero_size_rejected_with_evidence(self):
        self.assert_reason('INCOMPLETE_QUOTE', lambda: check(quote(ask_size='0'), evidence()))

    def test_quote_quality_is_independent_of_unit_evidence(self):
        self.assert_reason('EXCESSIVE_SPREAD', lambda: check(
            checked_quote('AAPL', '100', '200', TS, bid_size='40', ask_size='50'), evidence()))
        self.assert_reason('STALE_QUOTE', lambda: check(
            checked_quote('AAPL', '100', '100.01', '2026-11-17T17:59:59Z',
                          bid_size='40', ask_size='50'), evidence()))


class CliUnitTests(unittest.TestCase):
    BASE = ['--symbol', 'AAPL', '--start', '2026-11-13T14:30:00Z',
            '--end', '2026-11-13T21:00:00Z', '--feed', 'iex',
            '--quote-max-age-seconds', '120', '--required-bid-shares', '2',
            '--required-ask-shares', '2', '--max-spread-bps', '30']

    def run_cli(self, args, broker):
        out, err = io.StringIO(), io.StringIO()
        with patch('broker.market_inspect.AlpacaPaperReadOnly.from_environment', return_value=broker):
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                try:
                    cli(args)
                    code = 0
                except SystemExit as exc:
                    code = exc.code
        return code, out.getvalue(), err.getvalue()

    def broker(self):
        class Broker:
            def get_stock_bars(self, *a, **kw): return ()
            def get_verified_quote(self, *a, **kw):
                return checked_quote('AAPL', '100', '100.01',
                                     '2026-11-18T17:59:59Z', bid_size='40', ask_size='50')
        return Broker()

    def test_no_evidence_refuses_without_implicit_units(self):
        with patch('broker.market_inspect.datetime') as clock:
            clock.now.return_value = NOW
            code, output, _ = self.run_cli(self.BASE, self.broker())
        self.assertEqual(code, 2)
        self.assertEqual(json.loads(output)['quote_quality']['reason'], 'QUOTE_SIZE_UNIT_UNVERIFIED')

    def test_previous_ambiguous_flags_are_rejected(self):
        with self.assertRaises(SystemExit) as c, contextlib.redirect_stderr(io.StringIO()):
            cli(self.BASE + ['--required-bid-size', '100'])
        self.assertEqual(c.exception.code, 2)

    def test_bad_evidence_json_refused_without_traceback(self):
        for payload in ('{"unit": "SHARES"}', 'not json',
                        '{"feed":"iex","symbol":"AAPL","unit":"SHARES","verified_at":"2026-11-18T17:00:00Z","verified_by":"test","source_reference":"test","shares_per_unit":true}'):
            with self.subTest(payload=payload), tempfile.TemporaryDirectory() as tmp:
                file = Path(tmp) / 'evidence.json'
                file.write_text(payload)
                with patch('broker.market_inspect.datetime') as clock:
                    clock.now.return_value = NOW
                    code, _, stderr = self.run_cli(self.BASE + ['--quote-size-evidence-json', str(file)], self.broker())
                self.assertEqual(code, 2)
                self.assertNotIn('Traceback', stderr)

    def test_operator_attested_shares_success_is_labeled_not_broker_verified(self):
        e = evidence()
        with tempfile.TemporaryDirectory() as tmp:
            file = Path(tmp) / 'evidence.json'
            file.write_text(json.dumps(dict(feed=e.feed, symbol=e.symbol, unit=e.unit,
                verified_at=e.verified_at, verified_by=e.verified_by,
                source_reference=e.source_reference, shares_per_unit=None, valid_until=e.valid_until)))
            with patch('broker.market_inspect.datetime') as clock:
                clock.now.return_value = NOW
                code, output, stderr = self.run_cli(self.BASE + ['--quote-size-evidence-json', str(file)], self.broker())
        self.assertEqual(code, 0, stderr)
        result = json.loads(output)
        self.assertEqual(result['quote_size_evidence']['status'], 'OPERATOR_ATTESTED')
        self.assertEqual(result['execution_quote_policy_passed'], True)
        self.assertEqual(result['quote_size_evidence']['valid_until'], e.valid_until)
        self.assertEqual(result['mode'], 'ALPACA_PAPER_READ_ONLY')


if __name__ == '__main__':
    unittest.main()
