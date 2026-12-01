"""Rev.4.5 explicit evidence validity, conservative round-lot review and no-network preflight."""
import contextlib
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from broker.market_data import QuoteQualityError, QuoteSizeEvidence, checked_quote, validate_execution_quote
from broker.market_inspect import main as inspect

D = Decimal
AT = datetime(2026, 11, 18, 18, 0, tzinfo=timezone.utc)


def evidence(*, unit='SHARES', verified='2026-11-18T17:00:00Z',
             until='2026-11-25T17:00:00Z', factor=None, feed='iex', symbol='AAPL'):
    return QuoteSizeEvidence(feed, symbol, unit, verified, 'synthetic-test',
                             'TEST ONLY, NOT BROKER EVIDENCE', factor, until)


def qualify(q, attestation, *, now=AT):
    return validate_execution_quote(
        q, feed='iex', size_evidence=attestation, as_of=now,
        max_age=timedelta(seconds=120), required_bid_shares=D('2'),
        required_ask_shares=D('2'), max_spread_bps=D('100'))


def quote(*, bid_size='10', ask_size='10'):
    return checked_quote('AAPL', '100', '100.01', '2026-11-18T17:59:59Z',
                         bid_size=bid_size, ask_size=ask_size)


class EvidenceLifecycleTests(unittest.TestCase):
    def refusal(self, expected, call):
        with self.assertRaises(QuoteQualityError) as caught:
            call()
        self.assertEqual(caught.exception.code, expected)

    def test_expiry_is_required(self):
        with self.assertRaises(ValueError):
            evidence(until='')

    def test_expired_evidence_refuses_execution(self):
        self.refusal('QUOTE_SIZE_UNIT_UNVERIFIED', lambda: qualify(
            quote(), evidence(until='2026-11-18T17:59:59Z')))

    def test_exact_expiry_boundary_is_exclusive(self):
        self.refusal('QUOTE_SIZE_UNIT_UNVERIFIED', lambda: qualify(
            quote(), evidence(until='2026-11-18T18:00:00Z')))

    def test_validity_more_than_30_days_rejected(self):
        with self.assertRaises(ValueError):
            evidence(until='2026-12-19T17:00:00Z')

    def test_bad_order_future_and_equal_expiry_rejected(self):
        for until in ('2026-11-18T17:00:00Z', '2026-11-17T17:00:00Z'):
            with self.subTest(until=until), self.assertRaises(ValueError):
                evidence(until=until)
        self.refusal('QUOTE_SIZE_UNIT_UNVERIFIED', lambda: qualify(
            quote(), evidence(verified='2026-11-19T17:00:00Z',
                              until='2026-11-25T17:00:00Z')))

    def test_round_lot_may_and_november_boundaries(self):
        # No guessed semiannual lot multiplier. These numbers are synthetic.
        for verified, bad_until in (
            ('2026-04-29T13:00:00Z', '2026-05-02T00:00:00Z'),
            ('2026-10-30T13:00:00Z', '2026-11-02T00:00:00.000000001Z'),
        ):
            with self.subTest(verified=verified), self.assertRaises(ValueError):
                evidence(unit='ROUND_LOTS', factor=D('100'),
                         verified=verified, until=bad_until)
        good = evidence(unit='ROUND_LOTS', factor=D('100'),
                        verified='2026-04-29T13:00:00Z', until='2026-05-01T00:00:00Z')
        self.assertEqual(good.unit, 'ROUND_LOTS')

    def test_verified_round_lot_period_can_qualify_only_within_validity(self):
        valid = evidence(unit='ROUND_LOTS', factor=D('20'),
                         verified='2026-11-18T17:00:00Z', until='2026-11-25T17:00:00Z')
        self.assertIsNotNone(qualify(quote(), valid))

    def test_zero_size_precedes_unknown_or_expired_evidence(self):
        self.refusal('INCOMPLETE_QUOTE', lambda: qualify(quote(ask_size='0'), None))
        self.refusal('INCOMPLETE_QUOTE', lambda: qualify(
            quote(bid_size='0'), evidence(until='2026-11-18T17:59:59Z')))
        from dataclasses import replace
        self.refusal('MALFORMED_QUOTE', lambda: qualify(replace(quote(), ask_size=D('-1')), None))


class PreflightTests(unittest.TestCase):
    BASE = ['--symbol', 'AAPL', '--start', '2026-11-13T14:30:00Z',
            '--end', '2026-11-13T21:00:00Z', '--feed', 'iex',
            '--quote-max-age-seconds', '120', '--required-bid-shares', '2',
            '--required-ask-shares', '2', '--max-spread-bps', '30']

    def invoke(self, content):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / 'evidence.json'
            path.write_text(content)
            with patch('broker.market_inspect.AlpacaPaperReadOnly.from_environment') as factory:
                with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                    with self.assertRaises(SystemExit) as caught:
                        inspect(self.BASE + ['--quote-size-evidence-json', str(path)])
                self.assertEqual(caught.exception.code, 2)
                factory.assert_not_called()

    def test_bad_json_prevents_network(self):
        self.invoke('{not json')

    def test_missing_expiry_prevents_network(self):
        self.invoke(json.dumps(dict(feed='iex', symbol='AAPL', unit='SHARES',
                                   verified_at='2026-11-18T17:00:00Z',
                                   verified_by='test', source_reference='test', shares_per_unit=None)))

    def test_expired_evidence_prevents_network(self):
        self.invoke(json.dumps(dict(feed='iex', symbol='AAPL', unit='SHARES',
                                   verified_at='2026-11-18T17:00:00Z',
                                   valid_until='2026-11-18T18:00:00Z',
                                   verified_by='test', source_reference='test', shares_per_unit=None)))

    def test_wrong_feed_prevents_network(self):
        self.invoke(json.dumps(dict(feed='sip', symbol='AAPL', unit='SHARES',
                                   verified_at='2026-11-18T17:00:00Z',
                                   valid_until='2026-11-25T17:00:00Z',
                                   verified_by='test', source_reference='test', shares_per_unit=None)))

    def test_invalid_multiplier_prevents_network(self):
        self.invoke(json.dumps(dict(feed='iex', symbol='AAPL', unit='ROUND_LOTS',
                                   verified_at='2026-11-18T17:00:00Z',
                                   valid_until='2026-11-25T17:00:00Z',
                                   verified_by='test', source_reference='test', shares_per_unit='NaN')))


if __name__ == '__main__':
    unittest.main()
