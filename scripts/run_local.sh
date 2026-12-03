#!/bin/sh
set -eu
cd "$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)"

runtime_python=${SEARCH_QUALITY_PYTHON:-.venv/bin/python}
if [ ! -x "$runtime_python" ]; then
  echo 'Python 가상환경을 설치하거나 SEARCH_QUALITY_PYTHON을 지정하세요. docs/chrome_setup.md 참고.' >&2
  exit 1
fi

export TOKENIZERS_PARALLELISM=false
exec "$runtime_python" -m src.api.run
