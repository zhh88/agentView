"""Load simple KEY=VALUE .env files without external dependencies."""

from __future__ import annotations

import os
from pathlib import Path

from .ir import base_dir


def load_dotenv(root: str | Path | None = None) -> list[str]:
    root_path = Path(root) if root else base_dir()
    candidates = [root_path / ".env", Path.cwd() / ".env"]
    loaded: list[str] = []
    seen: set[Path] = set()
    for path in candidates:
        resolved = path.resolve()
        if resolved in seen or not path.is_file():
            continue
        seen.add(resolved)
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except OSError:
            continue
        for raw in lines:
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            key = key.strip()
            if key.startswith("export "):
                key = key[7:].strip()
            value = value.strip()
            if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
                value = value[1:-1]
            if key and key not in os.environ:
                os.environ[key] = value
        loaded.append(str(path))
    return loaded
