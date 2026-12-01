"""Read-only market-data validation with explicit completeness and freshness policies.

These functions reject questionable observations rather than inventing replacements.
"""
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import re

from broker.port import BrokerError, BrokerUnavailable, Quote


class QuoteQualityError(BrokerError):
    """Execution-ineligible quote with a stable, sanitized failure code."""

    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


def checked_quote(symbol: str, bid: object, ask: object, timestamp: object, *,
                  bid_size: object = None, ask_size: object = None) -> Quote:
    """Accept only structurally complete, two-sided stock quotes. No price inference."""
    stock_symbol(symbol)
    if bid is None or ask is None:
        raise QuoteQualityError('INCOMPLETE_QUOTE')
    for value in (bid, ask):
        if type(value) not in (Decimal, str, int):
            raise QuoteQualityError('MALFORMED_QUOTE')
    try:
        b, a = Decimal(bid), Decimal(ask)
    except (ValueError, TypeError, ArithmeticError):
        raise QuoteQualityError('MALFORMED_QUOTE') from None
    if not b.is_finite() or not a.is_finite() or b < 0 or a < 0:
        raise QuoteQualityError('MALFORMED_QUOTE')
    if b == 0 or a == 0:
        raise QuoteQualityError('INCOMPLETE_QUOTE')
    if b > a:
        raise QuoteQualityError('CROSSED_QUOTE')
    try:
        broker_time(timestamp)
    except BrokerUnavailable:
        raise QuoteQualityError('MALFORMED_QUOTE') from None
    sizes = []
    for size in (bid_size, ask_size):
        if size is None:
            sizes.append(None)
            continue
        if type(size) not in (Decimal, str, int):
            raise QuoteQualityError('MALFORMED_QUOTE')
        try:
            parsed = Decimal(size)
        except (ValueError, TypeError, ArithmeticError):
            raise QuoteQualityError('MALFORMED_QUOTE') from None
        if not parsed.is_finite() or parsed < 0:
            raise QuoteQualityError('MALFORMED_QUOTE')
        sizes.append(parsed)
    return Quote(symbol, b, a, timestamp, *sizes)

_RFC3339 = re.compile(r'^(\d{4}-\d\d-\d\d[Tt]\d\d:\d\d:\d\d)(?:\.(\d{1,9}))?(Z|z|[+-]\d\d:\d\d)$')
_SYMBOL = re.compile(r'^[A-Z][A-Z.]{0,14}$')


def stock_symbol(symbol: str) -> str:
    if not isinstance(symbol, str) or not _SYMBOL.fullmatch(symbol):
        raise ValueError('US equity symbol must be uppercase ASCII letters or dots')
    return symbol


def broker_time(value: str) -> datetime:
    """Parse RFC3339 timestamp (up to Alpaca's 9-digit fractional precision)."""
    if not isinstance(value, str):
        raise BrokerUnavailable('Broker timestamp missing or invalid')
    match = _RFC3339.fullmatch(value)
    if match is None:
        raise BrokerUnavailable('Broker timestamp is not RFC3339')
    base, fraction, offset = match.groups()
    try:
        if offset.lower() == 'z':
            offset = '+00:00'
        dt = datetime.fromisoformat(base + ('.' + (fraction or '')[:6] if fraction else '') + offset)
    except ValueError as exc:
        raise BrokerUnavailable('Broker timestamp invalid') from exc
    if dt.utcoffset() is None:
        raise BrokerUnavailable('Broker timestamp lacks UTC offset')
    return dt.astimezone(timezone.utc)


def broker_time_order_key(value: str) -> tuple[datetime, int]:
    """Exact RFC3339 nanosecond ordering; datetime alone truncates to microseconds."""
    timestamp = broker_time(value)
    match = _RFC3339.fullmatch(value)
    # broker_time has already validated the syntax and calendar date.
    fraction = (match.group(2) or '').ljust(9, '0')
    return timestamp, int(fraction[6:9])


def positive_decimal(value: object, field: str, *, allow_zero: bool = False) -> Decimal:
    if isinstance(value, bool) or isinstance(value, float):
        raise BrokerUnavailable(f'Invalid broker {field} precision/type')
    try:
        result = Decimal(value) if isinstance(value, (Decimal, str, int)) else None
    except Exception as exc:
        raise BrokerUnavailable(f'Invalid broker {field}') from exc
    if result is None or not result.is_finite() or result < 0 or (result == 0 and not allow_zero):
        raise BrokerUnavailable(f'Invalid broker {field}')
    return result


@dataclass(frozen=True)
class StockBar:
    symbol: str
    timestamp: str
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    volume: Decimal
    trade_count: int
    vwap: Decimal | None


def parse_stock_bar(symbol: str, entry: dict) -> StockBar:
    stock_symbol(symbol)
    if not isinstance(entry, dict):
        raise BrokerUnavailable('Invalid stock bar object')
    try:
        timestamp = entry['t']
        broker_time(timestamp)
        o, h, l, c = (positive_decimal(entry[name], name) for name in ('o', 'h', 'l', 'c'))
        volume = positive_decimal(entry['v'], 'volume', allow_zero=True)
        count = entry['n']
        if type(count) is not int or count < 0:
            raise BrokerUnavailable('Invalid stock bar trade count')
        vwap = positive_decimal(entry['vw'], 'vwap') if 'vw' in entry and entry['vw'] is not None else None
        if l > min(o, c, h) or h < max(o, c, l) or (volume == 0 and count > 0) or (vwap is not None and not l <= vwap <= h):
            raise BrokerUnavailable('Inconsistent stock bar OHLC or volume')
    except KeyError as exc:
        raise BrokerUnavailable('Incomplete stock bar') from exc
    return StockBar(symbol, timestamp, o, h, l, c, volume, count, vwap)


def validate_quote(quote: Quote, *, as_of: datetime, max_age: timedelta,
                   max_future_skew: timedelta = timedelta(seconds=2)) -> Quote:
    """Reject stale, future-dated, crossed, zero or non-Decimal quotes."""
    if as_of.tzinfo is None or as_of.utcoffset() is None:
        raise ValueError('as_of must be timezone aware')
    if max_age <= timedelta(0) or max_future_skew < timedelta(0):
        raise ValueError('Invalid quote freshness policy')
    if not isinstance(quote, Quote):
        raise BrokerUnavailable('Invalid quote type')
    stock_symbol(quote.symbol)
    if quote.bid is None or quote.ask is None:
        raise QuoteQualityError('INCOMPLETE_QUOTE')
    for value in (quote.bid, quote.ask):
        if type(value) is not Decimal or not value.is_finite() or value < 0:
            raise QuoteQualityError('MALFORMED_QUOTE')
    if quote.bid == 0 or quote.ask == 0:
        raise QuoteQualityError('INCOMPLETE_QUOTE')
    if quote.bid > quote.ask:
        raise QuoteQualityError('CROSSED_QUOTE')
    try:
        timestamp = broker_time(quote.timestamp)
    except BrokerUnavailable:
        raise QuoteQualityError('MALFORMED_QUOTE') from None
    delta = as_of.astimezone(timezone.utc) - timestamp
    if delta > max_age:
        raise QuoteQualityError('STALE_QUOTE')
    if delta < -max_future_skew:
        raise QuoteQualityError('FUTURE_DATED_QUOTE')
    for size in (quote.bid_size, quote.ask_size):
        if size is not None and (type(size) is not Decimal or not size.is_finite() or size < 0):
            raise QuoteQualityError('MALFORMED_QUOTE')
    return quote



def first_round_lot_review_weekday(year: int, month: int) -> datetime:
    """Conservative UTC review cutoff: first weekday of a May/November cycle.

    This is a policy cutoff, not certification of an exchange calendar or an
    actual new security-specific lot assignment. Early UTC refusal is safe.
    May 1-3 and November 1-3 have no regular US stock exchange holidays.
    """
    if month not in (5, 11) or type(year) is not int:
        raise ValueError('Round-lot review date must be May or November')
    day = datetime(year, month, 1, tzinfo=timezone.utc)
    return day + timedelta(days=(7 - day.weekday()) if day.weekday() >= 5 else 0)

# A unit declaration is *not* automatic verification of Alpaca's API semantics.
# Operators must retain independent evidence; no feeds are assumed verified.
@dataclass(frozen=True)
class QuoteSizeEvidence:
    feed: str
    symbol: str
    unit: str
    verified_at: str
    verified_by: str
    source_reference: str
    shares_per_unit: Decimal | None = None
    valid_until: str = ""

    def __post_init__(self):
        if self.feed not in ('iex', 'sip', 'delayed_sip'):
            raise ValueError('Unknown quote-size evidence feed')
        stock_symbol(self.symbol)
        if self.unit not in ('SHARES', 'ROUND_LOTS'):
            raise ValueError('Quote-size unit must be SHARES or ROUND_LOTS')
        # Expiry is mandatory. An attestation never gains unlimited lifetime.
        verified = broker_time(self.verified_at)
        if not isinstance(self.valid_until, str) or not self.valid_until:
            raise ValueError('Quote-size evidence valid_until is required')
        expires = broker_time(self.valid_until)
        if expires <= verified:
            raise ValueError('Quote-size evidence must expire after verification')
        # A conservative 30-day maximum on all operator attestations.
        if expires - verified > timedelta(days=30):
            raise ValueError('Quote-size evidence validity exceeds 30 days')
        if (not isinstance(self.verified_by, str) or not self.verified_by.strip()
                or not isinstance(self.source_reference, str) or not self.source_reference.strip()):
            raise ValueError('Quote-size evidence requires operator and source reference')
        if self.unit == 'SHARES':
            if self.shares_per_unit is not None:
                raise ValueError('SHARES evidence cannot declare a lot multiplier')
        elif (type(self.shares_per_unit) is not Decimal or not self.shares_per_unit.is_finite()
              or self.shares_per_unit <= 0):
            raise ValueError('ROUND_LOTS requires a verified positive Decimal shares_per_unit')
        if self.unit == 'ROUND_LOTS':
            # The semiannual reset takes effect on the first business day of
            # May/November. The first weekday is the applicable boundary for
            # these two months (neither has a regular US-market holiday in
            # its first three calendar days). UTC midnight is deliberately
            # conservative relative to the US market's opening time.
            # Crucially, an attestation on a weekend May 1 / November 1 is
            # still in the *old* period: it must not survive Monday's reset.
            boundaries = (first_round_lot_review_weekday(year, month)
                          for year in (verified.year, verified.year + 1)
                          for month in (5, 11))
            boundary = min(b for b in boundaries if b > verified)
            if broker_time_order_key(self.valid_until) > (boundary, 0):
                raise ValueError('ROUND_LOTS evidence crosses May/November first-business-day review boundary')


def quote_size_shares(quote: Quote, *, feed: str,
                      evidence: QuoteSizeEvidence | None, as_of: datetime) -> tuple[Decimal, Decimal]:
    """Convert raw bs/as only under explicitly scoped, operator-confirmed evidence.

    This checks evidence *structure*, not the independent truth of an operator's
    attribution; external confirmation is a separate qualification gate.
    """
    if as_of.tzinfo is None or as_of.utcoffset() is None:
        raise ValueError('as_of must be timezone aware')
    for value in (quote.bid_size, quote.ask_size):
        if value is None:
            raise QuoteQualityError('INCOMPLETE_QUOTE')
        if type(value) is not Decimal or not value.is_finite() or value < 0:
            raise QuoteQualityError('MALFORMED_QUOTE')
        if value == 0:
            raise QuoteQualityError('INCOMPLETE_QUOTE')
    if evidence is None or type(evidence) is not QuoteSizeEvidence:
        raise QuoteQualityError('QUOTE_SIZE_UNIT_UNVERIFIED')
    if feed != evidence.feed or quote.symbol != evidence.symbol:
        raise QuoteQualityError('QUOTE_SIZE_UNIT_UNVERIFIED')
    if not broker_time(evidence.verified_at) <= as_of.astimezone(timezone.utc) < broker_time(evidence.valid_until):
        raise QuoteQualityError('QUOTE_SIZE_UNIT_UNVERIFIED')
    factor = Decimal(1) if evidence.unit == 'SHARES' else evidence.shares_per_unit
    return quote.bid_size * factor, quote.ask_size * factor


def validate_execution_quote(quote: Quote, *, feed: str, size_evidence: QuoteSizeEvidence | None,
                             as_of: datetime, max_age: timedelta,
                             required_bid_shares: Decimal, required_ask_shares: Decimal,
                             max_spread_bps: Decimal,
                             max_future_skew: timedelta = timedelta(seconds=2)) -> Quote:
    """Eligibility only; NOT order authorization or a guarantee of fill liquidity.

    Unverified size units fail closed, regardless of quote price/spread quality.
    Callers express all quantity thresholds in shares, never ambiguous raw bs/as.
    """
    for name, value in (('required_bid_shares', required_bid_shares),
                        ('required_ask_shares', required_ask_shares),
                        ('max_spread_bps', max_spread_bps)):
        if type(value) is not Decimal or not value.is_finite() or value <= 0:
            raise ValueError(f'{name} must be a positive finite Decimal')
    validate_quote(quote, as_of=as_of, max_age=max_age, max_future_skew=max_future_skew)
    bid_shares, ask_shares = quote_size_shares(quote, feed=feed, evidence=size_evidence, as_of=as_of)
    if bid_shares < required_bid_shares or ask_shares < required_ask_shares:
        raise QuoteQualityError('INSUFFICIENT_QUOTE_SIZE')
    spread_bps = (quote.ask - quote.bid) * Decimal('10000') / quote.bid
    if spread_bps > max_spread_bps:
        raise QuoteQualityError('EXCESSIVE_SPREAD')
    return quote


def validate_clock_alignment(*, local_time: datetime, broker_timestamp: str,
                             max_skew: timedelta) -> datetime:
    """Fail closed when the host clock differs materially from broker time."""
    if local_time.tzinfo is None or local_time.utcoffset() is None or max_skew <= timedelta(0):
        raise ValueError('Invalid clock alignment policy')
    try:
        remote = broker_time(broker_timestamp)
    except BrokerUnavailable:
        raise QuoteQualityError('BROKER_CLOCK_INVALID') from None
    if abs((local_time.astimezone(timezone.utc) - remote).total_seconds()) > max_skew.total_seconds():
        raise QuoteQualityError('CLOCK_SKEW')
    return remote
