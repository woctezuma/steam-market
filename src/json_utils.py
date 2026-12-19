import json
from pathlib import Path
from typing import Any


def load_json(fname: str) -> dict[str, Any]:
    with Path(fname).open(encoding="utf8") as f:
        return json.load(f)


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
            json.dump(data, f, indent=indent)
        else:
            json.dump(data, f)
