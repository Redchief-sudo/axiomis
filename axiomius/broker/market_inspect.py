"""Read-only paper market-data verification; no orders or file mutations."""
import argparse
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
import json

from broker.alpaca_paper import AlpacaPaperReadOnly
from broker.market_data import (QuoteQualityError, QuoteSizeEvidence, broker_time, stock_symbol,
                                validate_clock_alignment, validate_execution_quote)
from broker.port import BrokerError


def _load_quote_size_evidence(path: str) -> QuoteSizeEvidence:
    """Validate an operator evidence file before any network operations."""
    payload = json.loads(Path(path).read_text(encoding='utf-8'), parse_float=Decimal)
    if type(payload) is not dict or set(payload) != {
            'feed', 'symbol', 'unit', 'verified_at', 'valid_until', 'verified_by',
            'source_reference', 'shares_per_unit'}:
        raise ValueError('Invalid quote-size evidence fields')
    raw_factor = payload['shares_per_unit']
    if raw_factor is not None and type(raw_factor) not in (str, int, Decimal):
        raise ValueError('Invalid quote-size evidence multiplier')
    return QuoteSizeEvidence(
        feed=payload['feed'], symbol=payload['symbol'], unit=payload['unit'],
        verified_at=payload['verified_at'], valid_until=payload['valid_until'],
        verified_by=payload['verified_by'], source_reference=payload['source_reference'],
        shares_per_unit=Decimal(raw_factor) if raw_factor is not None else None)


def main(argv=None):
    parser = argparse.ArgumentParser(description='Axiomis Rev.4.5 paper READ-ONLY stock-data inspection')
    parser.add_argument('--symbol', required=True, help='Uppercase US equity ticker')
    parser.add_argument('--start', required=True, help='RFC3339 historical bar start')
    parser.add_argument('--end', required=True, help='RFC3339 historical bar end')
    parser.add_argument('--timeframe', choices=('1Min', '5Min', '15Min', '1Hour', '1Day'), default='1Min')
    parser.add_argument('--feed', choices=('iex', 'sip', 'delayed_sip'), default='iex')
    parser.add_argument('--max-pages', type=int, default=100)
    parser.add_argument('--page-size', type=int, default=1000, help='Bars per page (1..10000)')
    parser.add_argument('--clock-max-skew-seconds', type=int, help='Compare broker clock against host clock')
    parser.add_argument('--required-bid-shares', help='Minimum bid-side liquidity in SHARES')
    parser.add_argument('--required-ask-shares', help='Minimum ask-side liquidity in SHARES')
    parser.add_argument('--quote-size-evidence-json', help='Operator-confirmed feed/symbol unit evidence JSON (not automatic verification)')
    parser.add_argument('--max-spread-bps', help='Explicit execution-eligibility spread ceiling')
    parser.add_argument('--quote-max-age-seconds', type=int,
                        help='Optional quote freshness policy; may fail when markets are closed')
    args = parser.parse_args(argv)
    try:
        stock_symbol(args.symbol)
        start, end = broker_time(args.start), broker_time(args.end)
        if start >= end:
            raise ValueError('Start must be earlier than end')
        if args.max_pages < 1 or args.max_pages > 1000:
            raise ValueError('Invalid max-pages')
        if not 1 <= args.page_size <= 10000:
            raise ValueError('Invalid page-size')
        if args.clock_max_skew_seconds is not None and args.clock_max_skew_seconds < 1:
            raise ValueError('Invalid clock-max-skew-seconds')
        policies = (args.required_bid_shares, args.required_ask_shares, args.max_spread_bps)
        if any(value is not None for value in policies) and (
                not all(value is not None for value in policies) or args.quote_max_age_seconds is None):
            raise ValueError('Execution quote policy requires both share limits, spread limit and quote freshness')
        if args.quote_size_evidence_json is not None and not all(value is not None for value in policies):
            raise ValueError('Quote-size evidence requires a complete execution quote policy')
        if args.quote_max_age_seconds is not None and args.quote_max_age_seconds < 1:
            raise ValueError('Invalid quote-max-age-seconds')
        # All local evidence validation precedes transport initialization.
        evidence = (_load_quote_size_evidence(args.quote_size_evidence_json)
                    if args.quote_size_evidence_json is not None else None)
        if evidence is not None and (evidence.feed != args.feed or evidence.symbol != args.symbol):
            raise ValueError('Quote-size evidence feed/symbol mismatch')
        if evidence is not None:
            now = datetime.now(timezone.utc)
            if not broker_time(evidence.verified_at) <= now < broker_time(evidence.valid_until):
                raise ValueError('Quote-size evidence is not currently valid')
        broker = AlpacaPaperReadOnly.from_environment(stock_feed=args.feed)
        bars = broker.get_stock_bars(args.symbol, start=args.start, end=args.end,
                                     timeframe=args.timeframe, max_pages=args.max_pages,
                                     page_size=args.page_size)
        result = {'mode': 'ALPACA_PAPER_READ_ONLY', 'symbol': args.symbol,
                  'feed': args.feed, 'timeframe': args.timeframe, 'bar_count': len(bars),
                  'first_bar': bars[0].timestamp if bars else None,
                  'last_bar': bars[-1].timestamp if bars else None,
                  'requested_start': args.start, 'requested_end': args.end,
                  'historical_bars_complete_within_pagination_bound': True}
        if args.quote_max_age_seconds is not None:
            try:
                now = datetime.now(timezone.utc)
                as_of = now
                if args.clock_max_skew_seconds is not None:
                    as_of = validate_clock_alignment(
                        local_time=now, broker_timestamp=broker.get_clock().timestamp,
                        max_skew=timedelta(seconds=args.clock_max_skew_seconds))
                quote = broker.get_verified_quote(
                    args.symbol, as_of=as_of,
                    max_age=timedelta(seconds=args.quote_max_age_seconds))
                result['quote'] = {'bid': str(quote.bid), 'ask': str(quote.ask),
                                   'timestamp': quote.timestamp,
                                   'bid_size': str(quote.bid_size) if quote.bid_size is not None else None,
                                   'ask_size': str(quote.ask_size) if quote.ask_size is not None else None}
                if all(value is not None for value in policies):
                    validate_execution_quote(
                        quote, feed=args.feed, size_evidence=evidence,
                        as_of=as_of, max_age=timedelta(seconds=args.quote_max_age_seconds),
                        required_bid_shares=Decimal(args.required_bid_shares),
                        required_ask_shares=Decimal(args.required_ask_shares),
                        max_spread_bps=Decimal(args.max_spread_bps))
                    result['quote_size_evidence'] = {
                        'status': 'OPERATOR_ATTESTED', 'unit': evidence.unit,
                        'feed': evidence.feed, 'symbol': evidence.symbol,
                        'source_reference': evidence.source_reference,
                        'verified_at': evidence.verified_at,
                        'valid_until': evidence.valid_until,
                        'verified_by': evidence.verified_by
                    }
                    result['execution_quote_policy_passed'] = True
            except QuoteQualityError as exc:
                result['quote_quality'] = {'status': 'REFUSED', 'reason': exc.code}
                result['overall_status'] = 'REFUSED'
                print(json.dumps(result, indent=2))
                parser.exit(2, f'Market-data inspection refused: {exc.code}\n')
        result['overall_status'] = 'PASSED'
        print(json.dumps(result, indent=2))
    except (BrokerError, InvalidOperation, ValueError, TypeError, OSError, json.JSONDecodeError) as exc:
        parser.exit(2, f'Market-data inspection refused: {exc}\n')


if __name__ == '__main__':
    main()
