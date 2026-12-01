"""Fail-closed action interface; multi-agent arbitration not implemented."""
def decide(action):
    if action not in ('long','hold'):
        raise ValueError(f'Unsupported signal {action!r}')
    return action
