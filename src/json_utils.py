import json
from decimal import Decimal
from pathlib import Path
from typing import Any


def load_json(fname: str) -> dict[str, Any]:
    with Path(fname).open(encoding="utf8") as f:
        # Parse floats as Decimal, so that monetary values keep their exact
        # decimal representation instead of a binary float approximation.
        return json.load(f, parse_float=Decimal)


def _json_fallback(value: Any) -> float:
    if isinstance(value, Decimal):
        # Persist Decimal values as JSON numbers, to keep data files compatible.
        return float(value)

    error_message = f"Object of type {type(value).__name__} is not JSON serializable"
    raise TypeError(error_message)


def save_json(
    data: dict[str, Any],
    fname: str,
    *,
    prettify: bool = True,
    indent: int = 4,
) -> None:
    path = Path(fname)
    path.parent.mkdir(parents=True, exist_ok=True)

    with path.open("w", encoding="utf8") as f:
        if prettify:
            json.dump(data, f, indent=indent, default=_json_fallback)
        else:
            json.dump(data, f, default=_json_fallback)
