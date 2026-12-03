"""Loopback-only model server; no request access logs."""
import os
from pathlib import Path
import shlex


def load_local_settings():
    path = Path(__file__).resolve().parents[2] / ".env.local"
    if not path.is_file():
        return
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        key, separator, value = line.partition("=")
        if not separator or not key.startswith("SEARCH_QUALITY_"):
            raise ValueError("invalid_local_setting")
        parts = shlex.split(value, comments=True)
        if len(parts) != 1:
            raise ValueError("invalid_local_setting")
        os.environ.setdefault(key, parts[0])


def main():
    load_local_settings()
    import uvicorn
    uvicorn.run("src.api.main:app", host="127.0.0.1", port=8000, workers=1,
                access_log=False, log_level="warning")


if __name__ == "__main__":
    main()
