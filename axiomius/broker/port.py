"""Broker-neutral contracts. Decimal values are never converted to floats."""
from dataclasses import dataclass
from decimal import Decimal
from typing import Protocol, runtime_checkable


class BrokerError(RuntimeError):
    """Broker operation could not be verified; caller must fail closed."""


class BrokerUnavailable(BrokerError):
    pass


class BrokerAuthenticationError(BrokerError):
    """Authentication/authorization denied; retry requires operator action."""


class BrokerFillError(BrokerError):
    """An accepted simulated order could not be filled; not a submission rejection."""


class BrokerNotFound(BrokerError):
    """The requested resource is not visible in this broker response."""


class BrokerEvidenceError(BrokerError):
    """The broker returned malformed, contradictory, or unsupported evidence."""


class OrderOutcomeUnknown(BrokerError):
    """Submit/lookup outcome ambiguous; never automatically retry submission."""


class OrderRejected(BrokerError):
    """Definitively rejected without broker acceptance."""


class TradingDisabled(BrokerError):
    """Broker port does not permit submitting or cancelling orders."""


@dataclass(frozen=True)
class Account:
    account_id: str
    currency: str
    cash: Decimal
    equity: Decimal
    buying_power: Decimal
    status: str


@dataclass(frozen=True)
class Position:
    symbol: str
    quantity: Decimal
    avg_entry_price: Decimal
    market_value: Decimal


@dataclass(frozen=True)
class Quote:
    symbol: str
    bid: Decimal
    ask: Decimal
    timestamp: str
    bid_size: Decimal | None = None
    ask_size: Decimal | None = None


@dataclass(frozen=True)
class MarketClock:
    is_open: bool
    timestamp: str
    next_open: str
    next_close: str


@dataclass(frozen=True)
class OrderRequest:
    client_order_id: str
    symbol: str
    side: str
    quantity: Decimal
    order_type: str = 'market'
    time_in_force: str = 'day'

    def __post_init__(self):
        if not self.client_order_id or len(self.client_order_id) > 48:
            raise ValueError('client_order_id must be 1..48 characters')
        if not self.symbol or self.side not in ('buy', 'sell'):
            raise ValueError('invalid symbol or side')
        if not isinstance(self.quantity, Decimal) or not self.quantity.is_finite() or self.quantity <= 0:
            raise ValueError('quantity must be a positive finite Decimal')
        if self.order_type != 'market' or self.time_in_force not in ('day', 'gtc'):
            raise ValueError('unsupported order type or time in force')


@dataclass(frozen=True)
class Order:
    order_id: str
    client_order_id: str
    symbol: str
    side: str
    quantity: Decimal
    filled_quantity: Decimal
    status: str
    filled_avg_price: Decimal | None
    replaced_by_order_id: str | None = None
    order_type: str | None = None
    time_in_force: str | None = None
    replaces_order_id: str | None = None


@dataclass(frozen=True)
class Activity:
    activity_id: str
    order_id: str
    symbol: str
    side: str
    quantity: Decimal
    price: Decimal
    transaction_time: str


@runtime_checkable
class BrokerPort(Protocol):
    @property
    def venue(self) -> str: ...
    def get_account(self) -> Account: ...
    def get_positions(self) -> tuple[Position, ...]: ...
    def get_clock(self) -> MarketClock: ...
    def get_latest_quote(self, symbol: str) -> Quote: ...
    def get_orders(self) -> tuple[Order, ...]: ...
    def get_order_history_complete(self) -> tuple[Order, ...]: ...
    def get_order_history_since(self, start: str) -> tuple[Order, ...]: ...
    def get_order_history_window(self, start: str, end: str) -> tuple[Order, ...]: ...
    def get_order_by_client_order_id(self, client_order_id: str) -> Order | None: ...
    def get_order_by_id(self, order_id: str) -> Order:
        """Read a visible order by venue ID in the authenticated account.

        BrokerNotFound means visibility is unresolved. Neither this error nor
        a returned status establishes submission, fill, or reservation finality.
        """
        ...
    def get_activities(self, *, order_id: str | None = None,
                       max_pages: int = 100) -> tuple[Activity, ...]:
        """Read visible fills through an empty page or refuse within the request budget."""
        ...
    def submit_order(self, request: OrderRequest) -> Order: ...
    def cancel_order(self, order_id: str) -> None: ...
