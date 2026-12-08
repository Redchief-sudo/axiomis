"""Rev.5.2.2 conservative, read-only financial commitment assessment.

A market BUY has no enforceable maximum execution price in the current broker
contract. Reporting a computed dollar reservation from quotes would be false
precision. Accordingly this report NEVER authorizes dispatch or releases a risk
lock. It separates broker inventory from potential unfilled share obligations.
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import (Clamped, Context, Decimal, DecimalException, Inexact,
                     InvalidOperation, Overflow, localcontext)

from broker.port import BrokerError, BrokerPort
from order_control.journal import IntentIntegrityError, IntentJournal
from order_control.recovery import assess_broker_continuity

ZERO = Decimal('0')
# Fixed budget for the diagnostic, including 29 integer places at the journal's
# nine-place intent scale. Any lost nonzero digit or exponent overflow refuses
# the report. The caller's precision, exponent range and traps cannot change it.
_EXPOSURE_MATH = Context(prec=38, Emin=-38, Emax=37, clamp=0,
                         traps=[Inexact, InvalidOperation, Overflow, Clamped])
FINISHED = frozenset({'FILLED', 'BROKER_CANCELED', 'BROKER_EXPIRED', 'BROKER_REJECTED', 'WITHDRAWN'})
UNKNOWN = frozenset({'DISPATCH_PENDING', 'OUTCOME_UNKNOWN', 'REPLACED_REVIEW_REQUIRED'})
ACTIVE = frozenset({'PREPARED', 'BROKER_OPEN', 'PARTIALLY_FILLED', 'PENDING_CANCEL',
                    'PENDING_REPLACE', 'DONE_FOR_DAY', 'STOPPED', 'SUSPENDED', 'CALCULATED'})


@dataclass(frozen=True)
class ExposureReport:
    broker_cash: Decimal
    broker_buying_power: Decimal
    broker_positions: tuple[tuple[str, Decimal], ...]
    journal_potential_buy_shares: tuple[tuple[str, Decimal], ...]
    journal_potential_sell_shares: tuple[tuple[str, Decimal], ...]
    uncertain_client_ids: tuple[str, ...]
    replacement_client_ids: tuple[str, ...]
    market_buy_cash_requirement_unbounded: bool
    account_wide_open_order_coverage_unverified: bool = True
    dispatch_authorized: bool = False
    unbounded_replacement_symbols: tuple[str, ...] = ()
    broker_cash_negative: bool = False
    prepared_client_ids: tuple[str, ...] = ()
    unbounded_symbols_with_buys: tuple[str, ...] = ()


def _signed_cash(value: Decimal) -> Decimal:
    if not isinstance(value, Decimal) or not value.is_finite():
        raise IntentIntegrityError('Broker cash must be a finite Decimal')
    return value


def _quantity(value: Decimal) -> Decimal:
    if not isinstance(value, Decimal) or not value.is_finite() or value < ZERO:
        raise IntentIntegrityError('Financial quantity is not a finite nonnegative Decimal')
    return value


def assess_exposure(journal: IntentJournal, broker: BrokerPort) -> ExposureReport:
    """Get conservative share obligations only after a continuity assessment.

    Unknown submissions without replacement uncertainty are counted at their FULL original share quantity,
    even when the broker lookup currently says not-found. Observed partial fills
    of known orders reduce pending share commitment, while broker holdings are
    reported separately. This is not an independent attribution of all fills.
    All report arithmetic must be exact within the diagnostic's Decimal budget.
    """
    try:
        with localcontext(_EXPOSURE_MATH):
            return _assess_exposure(journal, broker)
    except DecimalException as exc:
        raise IntentIntegrityError('Exposure obligations cannot be represented exactly') from exc


def _assess_exposure(journal: IntentJournal, broker: BrokerPort) -> ExposureReport:
    continuity = assess_broker_continuity(journal, broker)
    if continuity.dispatch_authorized:
        raise IntentIntegrityError('Continuity result cannot authorize dispatch')
    try:
        account = broker.get_account()
        positions = broker.get_positions()
    except BrokerError as exc:
        raise IntentIntegrityError('Broker financial state unavailable') from exc
    if (account.account_id != journal.account_id or account.status != 'ACTIVE'
            or account.currency != 'USD'):
        raise IntentIntegrityError('Broker financial state identity mismatch')
    cash = _signed_cash(account.cash)
    buying_power = _quantity(account.buying_power)
    observed_positions: dict[str, Decimal] = {}
    for position in positions:
        if position.symbol in observed_positions:
            raise IntentIntegrityError('Duplicate broker position symbol')
        observed_positions[position.symbol] = _quantity(position.quantity)
    buys: dict[str, Decimal] = {}
    sells: dict[str, Decimal] = {}
    unknown: list[str] = []
    replacements: list[str] = []
    prepared: list[str] = []
    unbounded_symbols: set[str] = set()
    unbounded_buy_symbols: set[str] = set()
    for intent in journal.list_intents():
        state = intent.status
        if state in FINISHED:
            continue
        if state not in UNKNOWN | ACTIVE:
            raise IntentIntegrityError('Unknown local order state for exposure')
        if intent.side not in ('buy', 'sell'):
            raise IntentIntegrityError('Unknown order side')
        _quantity(intent.quantity)
        _quantity(intent.observed_filled_quantity)
        if intent.observed_filled_quantity > intent.quantity:
            raise IntentIntegrityError('Recorded fills exceed original order quantity')
        if state in UNKNOWN or state == 'PENDING_REPLACE':
            unknown.append(intent.client_order_id)
        if state == 'PREPARED':
            # A local-only intent is intentionally counted until explicitly withdrawn.
            prepared.append(intent.client_order_id)
        if state in ('REPLACED_REVIEW_REQUIRED', 'PENDING_REPLACE'):
            # Successor quantity is not constrained by the predecessor quantity.
            # No finite number may be advertised as the symbol's exposure cap.
            unbounded_symbols.add(intent.symbol)
            if intent.side == 'buy':
                unbounded_buy_symbols.add(intent.symbol)
        if state == 'REPLACED_REVIEW_REQUIRED':
            if not intent.replaced_by_order_id:
                raise IntentIntegrityError('Replacement successor not identified')
            replacements.append(intent.client_order_id)
        # The full amount remains potentially executable when the submission
        # outcome or successor is uncertain, irrespective of observed fills.
        outstanding = (intent.quantity if state in UNKNOWN else
                       intent.quantity - intent.observed_filled_quantity)
        bucket = buys if intent.side == 'buy' else sells
        bucket[intent.symbol] = bucket.get(intent.symbol, ZERO) + outstanding
    # Preserve BUY-side risk indicators before removing unbounded symbols from
    # finite share reports. A SELL replacement must not conceal a PREPARED BUY
    # for the same symbol, and a BUY replacement may have unknown successor size.
    buy_obligation_symbols = {symbol for symbol, amount in buys.items() if amount > ZERO}
    buy_obligation_symbols.update(unbounded_buy_symbols)
    unbounded_symbols_with_buys = unbounded_symbols & buy_obligation_symbols
    market_buy_cash_unbounded = bool(buy_obligation_symbols)
    # Other journal commitments in a symbol with an unresolved replacement
    # cannot turn that symbol's reported total into a misleading finite bound.
    for symbol in unbounded_symbols:
        buys.pop(symbol, None)
        sells.pop(symbol, None)
    return ExposureReport(cash, buying_power, tuple(sorted(observed_positions.items())),
                          tuple(sorted(buys.items())), tuple(sorted(sells.items())),
                          tuple(sorted(unknown)), tuple(sorted(replacements)),
                          market_buy_cash_unbounded,
                          True, False, tuple(sorted(unbounded_symbols)), cash < ZERO,
                          tuple(sorted(prepared)), tuple(sorted(unbounded_symbols_with_buys)))
