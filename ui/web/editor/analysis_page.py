"""Analysis of consumption and costs with the notice ``ui/navigation.py`` puts in its place when offline."""
from __future__ import annotations


def render() -> None:
    from ui.navigation import _VA_OFFLINE_NOTICE, wrap_offline_stub
    from ui.pages import page_consumer_analysis

    wrap_offline_stub(page_consumer_analysis.render, _VA_OFFLINE_NOTICE)()
