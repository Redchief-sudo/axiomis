"""Rev.4.6 first-business-day rollover evidence tests; all factors are synthetic."""
import contextlib
from datetime import datetime, timezone
from decimal import Decimal
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from broker.market_data import QuoteSizeEvidence, first_round_lot_review_weekday
from broker.market_inspect import main as inspect


def attested(verified, expires, *, unit='ROUND_LOTS'):
    return QuoteSizeEvidence('iex', 'AAPL', unit, verified, 'synthetic-test',
                             'SYNTHETIC TEST ONLY', Decimal('100') if unit == 'ROUND_LOTS' else None,
                             expires)


class RoundLotPeriodTests(unittest.TestCase):
    def test_first_weekday_for_weekends_and_weekday(self):
        self.assertEqual(first_round_lot_review_weekday(2027, 5),
                         datetime(2027, 5, 3, tzinfo=timezone.utc))
        self.assertEqual(first_round_lot_review_weekday(2026, 11),
                         datetime(2026, 11, 2, tzinfo=timezone.utc))
        self.assertEqual(first_round_lot_review_weekday(2026, 5),
                         datetime(2026, 5, 1, tzinfo=timezone.utc))
        with self.assertRaises(ValueError):
            first_round_lot_review_weekday(2027, 4)

    def test_may_weekend_evidence_must_not_survive_monday_reset(self):
        for verified in ('2027-04-30T15:00:00Z', '2027-05-01T13:00:00Z',
                         '2027-05-02T23:59:59.999999999Z'):
            with self.subTest(verified=verified), self.assertRaises(ValueError):
                attested(verified, '2027-05-20T00:00:00Z')

    def test_november_weekend_evidence_must_not_survive_monday_reset(self):
        for verified in ('2026-10-31T15:00:00Z', '2026-11-01T17:00:00Z'):
            with self.subTest(verified=verified), self.assertRaises(ValueError):
                attested(verified, '2026-11-10T00:00:00Z')

    def test_exact_cutoff_allowed_but_one_nanosecond_after_refused(self):
        attested('2027-05-01T12:00:00Z', '2027-05-03T00:00:00Z')
        with self.assertRaises(ValueError):
            attested('2027-05-01T12:00:00Z', '2027-05-03T00:00:00.000000001Z')
        attested('2026-11-01T12:00:00Z', '2026-11-02T00:00:00Z')
        with self.assertRaises(ValueError):
            attested('2026-11-01T12:00:00Z', '2026-11-02T00:00:00.000000001Z')

    def test_attestation_after_cutoff_enters_new_period(self):
        attested('2027-05-03T00:00:00Z', '2027-05-20T00:00:00Z')
        attested('2026-11-02T00:00:00Z', '2026-11-20T00:00:00Z')

    def test_shares_attestation_unaffected_by_lot_reset(self):
        attested('2027-05-01T12:00:00Z', '2027-05-20T00:00:00Z', unit='SHARES')
        attested('2026-11-01T12:00:00Z', '2026-11-20T00:00:00Z', unit='SHARES')

    def test_invalid_weekend_attestation_preflight_never_creates_client(self):
        record = dict(feed='iex', symbol='AAPL', unit='ROUND_LOTS',
                      verified_at='2027-05-01T12:00:00Z',
                      valid_until='2027-05-20T00:00:00Z',
                      verified_by='synthetic-test', source_reference='TEST ONLY',
                      shares_per_unit='100')
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'evidence.json'
            path.write_text(json.dumps(record))
            argv = ['--symbol','AAPL','--start','2027-05-01T00:00:00Z',
                    '--end','2027-05-02T00:00:00Z','--feed','iex',
                    '--quote-max-age-seconds','120','--required-bid-shares','2',
                    '--required-ask-shares','2','--max-spread-bps','30',
                    '--quote-size-evidence-json',str(path)]
            with patch('broker.market_inspect.AlpacaPaperReadOnly.from_environment') as factory:
                with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                    with self.assertRaises(SystemExit) as refusal:
                        inspect(argv)
                self.assertEqual(refusal.exception.code, 2)
                factory.assert_not_called()


if __name__ == '__main__':
    unittest.main()
