"""Signal-time exits; execution will occur on next market observation."""
def should_exit(position, current_price, recent_states, config):
    entry = position['entry_price']
    if current_price <= entry * (1 - config.stop_pct):
        return 'stop_loss_signal'
    if current_price >= entry * (1 + config.take_profit_pct):
        return 'take_profit_signal'
    if len(recent_states) >= config.exhaustion_bars and all(s not in ('breakout','early_trend') for s in recent_states[-config.exhaustion_bars:]):
        return 'trend_exhaustion'
    return None
