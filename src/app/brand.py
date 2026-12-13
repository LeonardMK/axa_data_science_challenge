"""Share the dashboard palette between Plotly figures and CSS."""

import json
from pathlib import Path

_PALETTE = json.loads(
    Path(__file__).with_name("brand.json").read_text(encoding="utf-8")
)
COLORS = _PALETTE["colors"]
TRIP_RAMP = [*_PALETTE["trip-ramp-tints"], COLORS["brand-blue"]]


def palette_style() -> str:
    declarations = "\n".join(
        f"    --{role}: {value};" for role, value in COLORS.items()
    )
    return f"<style>\n:root {{\n{declarations}\n}}\n</style>"
