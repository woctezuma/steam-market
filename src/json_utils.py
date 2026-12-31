import json
import os
import tempfile
import uuid
from decimal import Decimal
from pathlib import Path
from typing import Any, NoReturn


def load_json(fname: str) -> dict[str, Any]:
    with Path(fname).open(encoding="utf8") as f:
        # Parse floats as Decimal, so that monetary values keep their exact
        # decimal representation instead of a binary float approximation.
        return json.load(f, parse_float=Decimal)


def _json_fallback(value: Any) -> NoReturn:
    error_message = f"Object of type {type(value).__name__} is not JSON serializable"
    raise TypeError(error_message)


def _replace_decimals(
    value: Any,
    decimals: list[tuple[str, Decimal]],
    token_prefix: str,
) -> Any:
    if isinstance(value, Decimal):
        if not value.is_finite():
            error_message = f"Non-finite Decimal is not JSON serializable: {value}"
            raise ValueError(error_message)

        token = f"{token_prefix}{len(decimals)}"
        decimals.append((token, value))
        return token

    if isinstance(value, dict):
        return {
            key: _replace_decimals(item, decimals, token_prefix)
            for key, item in value.items()
        }

    if isinstance(value, (list, tuple)):
        return [_replace_decimals(item, decimals, token_prefix) for item in value]

    return value


def _dumps_with_decimals(data: dict[str, Any], *, indent: int | None) -> str:
    decimals: list[tuple[str, Decimal]] = []
    token_prefix = f"__steam_market_decimal_{uuid.uuid4().hex}_"
    transformed = _replace_decimals(data, decimals, token_prefix)
    serialized = json.dumps(transformed, indent=indent, default=_json_fallback)

    for token, value in decimals:
        serialized = serialized.replace(json.dumps(token), str(value))

    return serialized


def save_json(
    data: dict[str, Any],
    fname: str,
    *,
    prettify: bool = True,
    indent: int = 4,
    overwrite: bool = True,
) -> None:
    path = Path(fname)
    path.parent.mkdir(parents=True, exist_ok=True)
    serialized = _dumps_with_decimals(
        data,
        indent=indent if prettify else None,
    )

    descriptor, temporary_name = tempfile.mkstemp(
        dir=path.parent,
        prefix=f".{path.name}.",
        suffix=".tmp",
        text=True,
    )
    temporary_path = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "w", encoding="utf8") as f:
            f.write(serialized)
            f.flush()
            os.fsync(f.fileno())

        if overwrite:
            temporary_path.replace(path)
        else:
            os.link(temporary_path, path)
    finally:
        temporary_path.unlink(missing_ok=True)
