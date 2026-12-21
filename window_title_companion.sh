#!/usr/bin/env bash
set -euo pipefail

folder="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
venv="$folder/venv"
python_bin="$venv/bin/python"

if [[ ! -x "$python_bin" ]]; then
  python3 -m venv "$venv"
fi

if ! "$python_bin" -c 'import pywinctl' >/dev/null 2>&1; then
  "$python_bin" -m pip install 'pywinctl>=0.4.1,<0.5.0'
fi

exec "$python_bin" "$folder/window_title_companion.py" "$@"
