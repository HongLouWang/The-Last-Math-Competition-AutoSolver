"""Global pause: the stricter of config.json `pause` and Redis `tlmc:pause` wins."""

from tlmc.states import Pause

_ORDER = {Pause.none: 0, Pause.drain: 1, Pause.stop: 2}


def effective_pause(config_value: str, redis_value: Pause) -> Pause:
    cfg = Pause(config_value)
    return cfg if _ORDER[cfg] >= _ORDER[redis_value] else redis_value
