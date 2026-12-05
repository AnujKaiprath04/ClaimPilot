"""Write the API's OpenAPI document; the TypeScript client is generated from it.

uv run python -m claimpilot.app.openapi            # writes frontend/openapi.json
uv run python -m claimpilot.app.openapi --check    # fails if the file is stale
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from claimpilot.app.main import create_app
from claimpilot.config import Settings

DEFAULT_OUT = Path(__file__).resolve().parents[3] / "frontend" / "openapi.json"


def spec() -> dict[str, Any]:
    app = create_app(Settings.model_validate({"app_env": "test"}))
    return app.openapi()


def render() -> str:
    return json.dumps(spec(), indent=2, sort_keys=True) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args(argv)
    text = render()
    if args.check:
        if not args.out.is_file() or args.out.read_text() != text:
            sys.stderr.write(f"{args.out} is out of date: run `make client`\n")
            return 1
        return 0
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(text)
    sys.stdout.write(f"wrote {args.out}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
