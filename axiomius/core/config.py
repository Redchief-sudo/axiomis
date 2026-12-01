"""Validated, immutable configuration for offline market replay."""
from dataclasses import dataclass, fields
from decimal import Decimal, InvalidOperation


@dataclass(frozen=True)
class Config:
    symbol: str = 'BTCUSDT'
    starting_cash: Decimal = Decimal('100000')
    risk_per_trade: Decimal = Decimal('0.01')
    max_drawdown: Decimal = Decimal('0.05')
    max_exposure: Decimal = Decimal('0.25')
    stop_pct: Decimal = Decimal('0.02')
    take_profit_pct: Decimal = Decimal('0.02')
    fee_bps: Decimal = Decimal('10')
    slippage_bps: Decimal = Decimal('5')
    state_window: int = 10
    volume_window: int = 3
    low_volume_ratio: Decimal = Decimal('0.75')
    early_trend_volume_ratio: Decimal = Decimal('1.05')
    breakout_volume_ratio: Decimal = Decimal('1.5')
    min_price_momentum: Decimal = Decimal('0.001')
    quantity_step: Decimal = Decimal('0.00000001')
    reflexivity_cutoff: Decimal = Decimal('0.80')
    reflexivity_scale: Decimal = Decimal('1.5')
    signal_state_window: int = 5
    early_trend_min_count: int = 3
    price_momentum_bars: int = 3
    exhaustion_bars: int = 3

    def __post_init__(self):
        if not isinstance(self.symbol, str) or not self.symbol.strip():
            raise ValueError('symbol must be nonempty text')
        if type(self.state_window) is not int or self.state_window < 5:
            raise ValueError('state_window must be an integer >= 5')
        if type(self.volume_window) is not int or self.volume_window < 3 or self.volume_window > self.state_window:
            raise ValueError('volume_window must be 3..state_window')
        for key in ('signal_state_window', 'early_trend_min_count', 'price_momentum_bars', 'exhaustion_bars'):
            value = getattr(self, key)
            if type(value) is not int or value < 1:
                raise ValueError(f'{key} must be a positive integer')
        if not (self.early_trend_min_count <= self.signal_state_window <= self.state_window):
            raise ValueError('early_trend_min_count <= signal_state_window <= state_window required')
        if self.price_momentum_bars > self.state_window:
            raise ValueError('price_momentum_bars cannot exceed state_window')
        if self.exhaustion_bars > self.state_window:
            raise ValueError('exhaustion_bars cannot exceed state_window')
        for field in fields(self):
            if field.name in ('symbol', 'state_window', 'volume_window', 'signal_state_window', 'early_trend_min_count', 'price_momentum_bars', 'exhaustion_bars'):
                continue
            value = getattr(self, field.name)
            if not isinstance(value, (Decimal, str, int)) or isinstance(value, bool) or isinstance(value, float):
                raise ValueError(f'{field.name} must be a Decimal or decimal string, not float')
            try:
                parsed = Decimal(value)
            except (InvalidOperation, ValueError, TypeError) as exc:
                raise ValueError(f'{field.name} must be a valid decimal') from exc
            if not parsed.is_finite():
                raise ValueError(f'{field.name} must be finite')
            object.__setattr__(self, field.name, parsed)
        if self.starting_cash <= 0 or self.quantity_step <= 0:
            raise ValueError('starting_cash and quantity_step must be positive')
        for key in ('risk_per_trade', 'max_drawdown', 'max_exposure', 'stop_pct', 'take_profit_pct'):
            value = getattr(self, key)
            if not Decimal('0') < value < Decimal('1'):
                raise ValueError(f'{key} must be between 0 and 1')
        if self.fee_bps < 0 or self.fee_bps >= 10000 or self.slippage_bps < 0 or self.slippage_bps >= 10000:
            raise ValueError('fee_bps and slippage_bps must be within [0, 10000)')
        if not (0 < self.low_volume_ratio < self.early_trend_volume_ratio < self.breakout_volume_ratio):
            raise ValueError('volume thresholds must strictly increase')
        if not 0 <= self.reflexivity_cutoff < 1 or self.reflexivity_scale <= 0:
            raise ValueError('reflexivity cutoff must be [0,1), scale must be positive')
        if self.early_trend_volume_ratio <= 1:
            raise ValueError('early_trend_volume_ratio must exceed baseline (1)')
        if self.reflexivity_cutoff * self.reflexivity_scale <= self.early_trend_volume_ratio:
            raise ValueError('reflexivity cutoff times scale must exceed early_trend_volume_ratio')
        fee = self.fee_bps / Decimal('10000')
        slip = self.slippage_bps / Decimal('10000')
        modeled_roundtrip_loss = 1 - ((1 - slip) ** 2 * (1 - fee) / (1 + fee))
        if self.max_exposure * modeled_roundtrip_loss > self.max_drawdown / Decimal('2'):
            raise ValueError('modeled round-trip cost at maximum exposure exceeds half the drawdown budget')
        if not 0 <= self.min_price_momentum < 1:
            raise ValueError('min_price_momentum must be in [0, 1)')
