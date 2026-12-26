"""Shadow mode detection (env only)."""
from __future__ import annotations

from pathlib import Path

from runtime_store.env_vars import is_truthy


def is_shadow_mode() -> bool:
    """True when ``EARNIE_SHADOW=1`` (never a config key)."""
    return is_truthy("SHADOW")


def is_shadow_config_readonly() -> bool:
    """True when Shadow must not write ``config_dir()``: the feed lies inside it (or path error)."""
    if not is_shadow_mode():
        return False
    from runtime_store.persist_paths import config_dir
    from runtime_store.shadow.feed import feed_dir

    try:
        cfg = Path(config_dir()).resolve()
        feed = feed_dir().resolve()
    except OSError:
        return True
    try:
        feed.relative_to(cfg)
    except ValueError:
        return False
    return True
