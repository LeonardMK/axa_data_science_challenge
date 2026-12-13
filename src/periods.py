"""Calendar window for the analysis datasets."""

from datetime import date

DEFAULT_END_MONTH = "2026-04"
MONTH_COUNT = 12


def months_ending(end_month: str) -> tuple[str, ...]:
    """Return the twelve consecutive calendar months ending at end_month."""
    try:
        end = date.fromisoformat(f"{end_month}-01")
    except ValueError as exc:
        raise ValueError("End month must be in YYYY-MM format.") from exc
    last = end.year * 12 + end.month - 1
    if last < 12 + MONTH_COUNT - 1:
        raise ValueError("End month must have eleven preceding calendar months.")
    return tuple(
        f"{month_index // 12:04d}-{month_index % 12 + 1:02d}"
        for month_index in range(last - MONTH_COUNT + 1, last + 1)
    )
