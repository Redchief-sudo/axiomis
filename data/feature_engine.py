"""Explicit features; no hidden or future information."""
def build_features(bar):
    return {'price': bar.price, 'volume': bar.volume}
