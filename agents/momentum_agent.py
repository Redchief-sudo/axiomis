"""Untrained baseline requires both bullish price momentum and supporting volume."""
from decimal import Decimal


def momentum_decision(state, state_memory, reflexivity, historical_prices, current_price, config):
    recent = state_memory[-config.signal_state_window:]
    if len(historical_prices) < config.price_momentum_bars:
        return 'hold'
    # No buying falling or sideways prices: both latest step and 3-step return positive.
    last = historical_prices[-1]
    base = historical_prices[-config.price_momentum_bars]
    if (current_price <= last or (current_price / base - Decimal('1')) < config.min_price_momentum):
        return 'hold'
    if (state in ('breakout', 'early_trend') and reflexivity > config.reflexivity_cutoff
            and recent.count('early_trend') >= config.early_trend_min_count):
        return 'long'
    return 'hold'
