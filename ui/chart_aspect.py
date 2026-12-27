"""Width:height ratio of the Monitor charts (``ui.chart_aspect_ratios`` in config.json)."""
from __future__ import annotations

import re

from ui.frontend import st
from ui.number_format import localized_figure
from ui.s2_viewport import is_phone_request

DEFAULT_MIN_HEIGHT_PX = 320
_BOX_PREFIX = "chart_aspect_"


def aspect_box_key(chart_id: str, instance: str = "") -> str:
    """Container key of one chart box; *instance* keeps several boxes on a page apart."""
    suffix = re.sub(r"[^A-Za-z0-9_-]", "_", instance or "main")
    return f"{_BOX_PREFIX}{chart_id}__{suffix}"


def aspect_css(chart_id: str, ratio: float, *, min_height_px: int) -> str:
    """CSS for every box of *chart_id*: height from the width at *ratio*, never below the floor."""
    if ratio <= 0:
        raise ValueError(f"Seitenverhältnis von {chart_id} muss > 0 sein (ist {ratio}).")
    selector = f'[class*="st-key-{_BOX_PREFIX}{chart_id}__"]'
    return (
        "<style>"
        f"{selector} {{ aspect-ratio: {ratio:g} / 1; min-height: {int(min_height_px)}px; }}"
        f'{selector} [data-testid="stPlotlyChart"] {{ height: 100%; }}'
        "</style>"
    )


def render_plotly_with_aspect(
    fig,
    *,
    chart_id: str,
    instance: str = "",
    min_height_px: int = DEFAULT_MIN_HEIGHT_PX,
    height_fraction: float = 1.0,
    **plotly_kwargs,
) -> None:
    """``st.plotly_chart`` in the aspect box of *chart_id*; phones keep the figure's height."""
    if not 0.0 < height_fraction <= 1.0:
        raise ValueError(f"Höhenanteil muss in (0, 1] liegen (ist {height_fraction}).")
    if is_phone_request():
        st.plotly_chart(localized_figure(fig), **plotly_kwargs)
        return
    import config

    ratio = config.get_ui_chart_aspect_ratio(chart_id) / height_fraction
    fig.update_layout(height=None)
    min_px = int(round(min_height_px * height_fraction))
    st.markdown(aspect_css(chart_id, ratio, min_height_px=min_px), unsafe_allow_html=True)
    with st.container(key=aspect_box_key(chart_id, instance)):
        st.plotly_chart(localized_figure(fig), height="stretch", **plotly_kwargs)
