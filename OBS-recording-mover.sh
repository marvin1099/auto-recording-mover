#!/usr/bin/env bash

folder="$(dirname "$0")"
venv="$folder/venv"
python_bin="$venv/bin/python"

# Create virtual environment if it doesn't exist
if [[ ! -x "$python_bin" ]]; then
  python -m venv "$venv"
fi

# Install dependencies only when they're missing or unusable
if ! "$python_bin" -c 'import obsws_python, pywinctl' >/dev/null 2>&1; then
  "$python_bin" -m pip install -r "$folder/requirements.txt" || exit 1
fi

# Run the Python script with all passed arguments
exec "$python_bin" "$folder/OBS-recording-mover.py" "$@"
