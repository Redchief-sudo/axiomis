"""Read-only reconciliation and ambiguous-order recovery without side effects."""
from dataclasses import dataclass
from decimal import Decimal
from uuid import UUID

from broker.market_data import broker_time_order_key
from broker.port import (Account, Activity, BrokerError, BrokerEvidenceError, BrokerNotFound,
                         BrokerPort, BrokerUnavailable, Order, OrderOutcomeUnknown)


_UNFILLED_ORDER_STATES = frozenset({
    'new', 'accepted', 'pending_new', 'accepted_for_bidding', 'held', 'rejected',
})
_ORDER_STATES = _UNFILLED_ORDER_STATES | {
    'partially_filled', 'filled', 'canceled', 'expired', 'replaced', 'pending_cancel',
    'pending_replace', 'done_for_day', 'stopped', 'suspended', 'calculated',
}


def _nonempty_text(value: object) -> bool:
    return isinstance(value, str) and bool(value) and value == value.strip()


def _same_order_id(left: str, right: str) -> bool:
    """Match opaque IDs exactly and allow case aliases of hyphenated UUIDs."""
    if left == right:
        return True
    normalized = left.lower()
    if normalized != right.lower():
        return False
    try:
        return str(UUID(normalized)) == normalized
    except ValueError:
        return False


def order_id_key(value: str) -> str:
    """Normalize case aliases of hyphenated UUIDs, leaving opaque IDs intact."""
    normalized = value.lower()
    return normalized if _same_order_id(value, normalized) else value


def validate_order_lookup(order: Order, order_id: str) -> Order:
    """Check a direct lookup's identity and internally coherent observation."""
    if not isinstance(order, Order):
        raise BrokerEvidenceError('Broker returned invalid order evidence')
    if not _nonempty_text(order.order_id) or not _same_order_id(order.order_id, order_id):
        raise BrokerEvidenceError('Broker returned a different order ID')
    if (not all(_nonempty_text(value) for value in (order.client_order_id, order.symbol,
                                                     order.order_type, order.time_in_force))
            or order.side not in ('buy', 'sell')):
        raise BrokerEvidenceError('Invalid broker order identity or terms')
    if not isinstance(order.status, str) or order.status not in _ORDER_STATES:
        raise BrokerEvidenceError('Unsupported broker order status')
    if (not isinstance(order.quantity, Decimal) or not order.quantity.is_finite()
            or not isinstance(order.filled_quantity, Decimal) or not order.filled_quantity.is_finite()
            or order.quantity <= 0 or not 0 <= order.filled_quantity <= order.quantity):
        raise BrokerEvidenceError('Invalid broker order quantities')
    filled = order.filled_quantity
    if ((order.status in _UNFILLED_ORDER_STATES and filled)
            or (order.status == 'filled' and filled != order.quantity)
            or (order.status == 'partially_filled' and not 0 < filled < order.quantity)):
        raise BrokerEvidenceError('Broker order status contradicts filled quantity')
    price = order.filled_avg_price
    if (bool(filled) != (price is not None)
            or price is not None and (not isinstance(price, Decimal) or not price.is_finite() or price <= 0)):
        raise BrokerEvidenceError('Invalid or missing broker average fill price')
    successor, predecessor = order.replaced_by_order_id, order.replaces_order_id
    for link in (successor, predecessor):
        if link is not None and (not _nonempty_text(link) or _same_order_id(link, order_id)):
            raise BrokerEvidenceError('Invalid broker replacement link')
    if successor is not None and predecessor is not None and _same_order_id(successor, predecessor):
        raise BrokerEvidenceError('Broker replacement links identify the same order')
    if (successor is not None) != (order.status == 'replaced'):
        raise BrokerEvidenceError('Broker replacement status and successor link disagree')
    return order


def inspect_order_by_id(broker: BrokerPort, order_id: str, *, expected_account_id: str) -> Order:
    """Perform an account-checked, read-only lookup with no journal side effects."""
    if not _nonempty_text(order_id) or not _nonempty_text(expected_account_id):
        raise ValueError('Order ID and expected account ID are required')
    try:
        account = broker.get_account()
    except BrokerNotFound:
        raise BrokerUnavailable('Expected broker account could not be verified') from None
    if (not isinstance(account, Account) or account.account_id != expected_account_id
            or account.status != 'ACTIVE' or account.currency != 'USD'):
        raise BrokerEvidenceError('Broker account does not match the expected active USD account')
    return validate_order_lookup(broker.get_order_by_id(order_id), order_id)


@dataclass(frozen=True)
class Reconciliation:
    matched: bool
    differences: tuple[str, ...]
    broker_positions: tuple
    broker_cash: Decimal


def reconcile_snapshot(broker: BrokerPort, expected_positions, *, expected_cash=None):
    """Compare broker truth to an independently provided expected snapshot.

    The offline replay ledger is NOT a broker ledger. Do not automatically use
    replay balances as expected values for a paper brokerage account.
    This is a point-in-time position/cash comparison; no account-wide fill history
    is read or claimed to have been reconciled. The account and position reads
    are non-atomic and must be performed on a quiescent account for strong evidence.
    """
    account = broker.get_account()
    positions = broker.get_positions()
    if account.status != 'ACTIVE':
        raise BrokerError('Broker account not active')
    actual = {}
    for pos in positions:
        if pos.symbol in actual or pos.quantity < 0:
            raise BrokerError('Duplicate or invalid broker position')
        actual[pos.symbol] = pos.quantity
    expected = {}
    for symbol, quantity in expected_positions.items():
        if not isinstance(quantity, Decimal) or not quantity.is_finite() or quantity < 0:
            raise ValueError('Expected quantities require nonnegative finite Decimal')
        if quantity:
            expected[symbol] = quantity
    differences = []
    for symbol in sorted(actual.keys() | expected.keys()):
        if actual.get(symbol, Decimal('0')) != expected.get(symbol, Decimal('0')):
            differences.append(f'position_mismatch:{symbol}')
    if expected_cash is not None:
        if not isinstance(expected_cash, Decimal) or not expected_cash.is_finite():
            raise ValueError('expected_cash must be finite Decimal')
        if account.cash != expected_cash:
            differences.append('cash_mismatch')
    return Reconciliation(not differences, tuple(differences), positions, account.cash)


def recover_by_client_order_id(broker: BrokerPort, client_order_id: str):
    """Read-only lookup of previously submitted order; never resubmits automatically.

    No result is UNKNOWN, not license to retry: provider consistency, outages,
    or activity delay may still hide an accepted order.
    """
    if not client_order_id:
        raise ValueError('client_order_id required')
    try:
        order = broker.get_order_by_client_order_id(client_order_id)
    except BrokerError as exc:
        raise OrderOutcomeUnknown('Could not conclusively recover order') from exc
    if order is None:
        raise OrderOutcomeUnknown('Order not found; outcome remains unknown')
    if not isinstance(order, Order) or order.client_order_id != client_order_id:
        raise BrokerError('Broker returned wrong client order ID')
    return order


def validate_activity(activity: Activity) -> Activity:
    """Require an identified, time-stamped fill with exact positive amounts."""
    if (not isinstance(activity, Activity)
            or not all(_nonempty_text(value) for value in
                       (activity.activity_id, activity.order_id, activity.symbol))
            or activity.side not in ('buy', 'sell')
            or any(not isinstance(value, Decimal) or not value.is_finite() or value <= 0
                   for value in (activity.quantity, activity.price))):
        raise BrokerEvidenceError('Invalid fill activity identity or amounts')
    broker_time_order_key(activity.transaction_time)
    return activity


def reconcile_order_fills(broker: BrokerPort, client_order_id: str):
    """Cross-check broker order quantity with FILL activities; no inferred fills.

    Broker reporting may lag, so a mismatch is a safety refusal, not proof of
    misconduct or authority to correct broker-side state.
    """
    order = recover_by_client_order_id(broker, client_order_id)
    if (not isinstance(order.order_id, str) or not order.order_id
            or not isinstance(order.quantity, Decimal) or not order.quantity.is_finite()
            or not isinstance(order.filled_quantity, Decimal) or not order.filled_quantity.is_finite()
            or order.quantity <= 0 or not 0 <= order.filled_quantity <= order.quantity):
        raise BrokerError('Invalid broker order identity or quantities')
    fills = tuple(validate_activity(a) for a in broker.get_activities(order_id=order.order_id))
    if any(a.order_id != order.order_id or a.symbol != order.symbol or a.side != order.side for a in fills):
        raise BrokerError('Broker fill identity or quantity mismatch')
    if sum((a.quantity for a in fills), Decimal('0')) != order.filled_quantity:
        raise BrokerError('Broker order and fill activity disagreement')
    return order, tuple(fills)
