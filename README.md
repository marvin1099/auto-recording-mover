# OBS Recording Mover

Automatically sorts completed OBS recordings into folders named after the active
window title. The recommended setup is an OBS-native script, with an optional
read-only title companion for a separate gaming PC.

Release downloads are available from the
[Codeberg releases](https://codeberg.org/marvin1099/auto-recording-mover/releases)
and the [GitHub mirror](https://github.com/marvin1099/auto-recording-mover/releases).

## Choose a setup

| Setup | Components | OBS WebSocket | Shared recording folder | Window-title source |
| --- | --- | --- | --- | --- |
| **1. OBS-native, standalone (recommended)** | `obs_recording_mover.py` | Not needed | Not needed; OBS moves its own files | Local command or `pywinctl` |
| **2. OBS-native, two-PC** | OBS script + `window_title_companion.py` | Not needed | Not needed; only titles cross the network | Companion on the gaming PC |
| **3. External CLI** | `OBS-recording-mover.py` | Required and enabled | Only needed when CLI and OBS use different PCs | The machine running the CLI |

These are alternatives, not scripts to run together for the same recording.
The companion is a helper for setup 2; it does not move recordings on its own.

## Setup 1: OBS-native, standalone (recommended)

The OBS script has no third-party Python dependencies and works without the
companion:

1. In OBS, open **Tools → Scripts**.
2. Click **+** and select [`obs_recording_mover.py`](obs_recording_mover.py).
3. Configure the script in the Scripts panel. The default destination base is
   `..`, so a recording is moved to
   `$recording_directory/../$window_title/`.

Folder names are restricted to safe single path components. If a target folder
already contains a recording with the same filename, the new file gets a
numbered suffix instead of replacing the existing recording.

With **Use application/binary name instead of window title** turned off, the
title source fallback order is:

1. The companion, if configured and reachable.
2. The configured local title command.
3. `pywinctl`, if it is available in OBS's Python environment.
4. `Desktop` if no local title source works.

When the checkbox is on, the same source order is used for the active
application's process/binary name. PyWinCtl reads it with `Window.getAppName()`;
the optional **Local application-name command** setting provides a separate
command for systems where PyWinCtl cannot retrieve it.

The title command is useful on Wayland (for example,
`kdotool getwindowname $(kdotool getactivewindow)`). It runs as a local shell
command, so only configure a command you trust.

### Optional: install `pywinctl` for OBS

The OBS script can use `pywinctl` to read the active window title, but it is
optional. Install it into the **same Python installation OBS is configured to
use**, not automatically into this project's `venv` or whichever Python happens
to run `pip`.

1. Identify the Python runtime OBS uses. On Windows and macOS, open
   **Tools → Scripts → Python Settings** and select a separately installed
   Python matching OBS's architecture and a version supported by your OBS
   release. On Linux, follow your OBS package's scripting instructions; its
   runtime is package-specific, and the Scripts dialog may not have a Python
   Settings tab.
2. Where pip installation is supported, run that runtime's Python executable
   with pip. Replace the placeholders with the executable selected in OBS or
   provided by the Linux package:

   **Windows (PowerShell):**
   ```powershell
   & "C:\path\to\OBS-python\python.exe" -m pip install pywinctl
   ```

   **macOS / Linux (shell):**
   ```bash
   "/path/to/OBS-python/bin/python3" -m pip install pywinctl
   ```

3. Restart OBS or reload the script.

Linux OBS packages can use different Python layouts, so follow the instructions
for your OBS package and make sure pip targets the Python runtime used by OBS.
Some distributions (including Arch Linux) mark their system Python as
externally managed, so pip may reject this command with a PEP 668 error even
when it is the Python runtime used by OBS. Do not bypass that protection with
`--break-system-packages`; use a distribution package for that Python runtime
if available, or use the local title command or companion instead. A project
virtual environment is not automatically visible to OBS. See the
[OBS scripting documentation](https://docs.obsproject.com/scripting) for
platform details.

Script settings include:

| Setting | Description |
| --- | --- |
| Destination base | Relative destination directory beside the recording. |
| Title polling interval | How often the active title is sampled while recording. |
| Local title command | Optional command that prints the active title. |
| Use application/binary name | Name recordings after the active process instead of its window title. |
| Local application-name command | Optional separate command used when app-name mode is enabled. |
| Companion URL / token | Optional companion base URL and bearer token. |
| Path translation | Optional JSON map for recording paths needing translation. |
| Title shorthand | JSON map from sanitized titles to shorter folder names. |
| Keywords / words | JSON arrays used when cleaning window titles. |

Path translation and shorthand values are JSON objects, for example
`{"/recordings": "/mnt/share/recordings"}` and
`{"Cool-Game-Deluxe": "Cool-Game"}`. Keywords and words are JSON arrays.

## Setup 2: OBS-native with a gaming-PC companion

Run [`window_title_companion.py`](window_title_companion.py) on the PC that runs
the game, and install [`obs_recording_mover.py`](obs_recording_mover.py) in OBS
on the streaming PC as in setup 1. The companion serves the active window title
and process/binary name; it does not expose OBS controls or other remote
commands. No recording folder share is needed because OBS moves its local
recording files; only window/app names cross the network.

The helper creates a local virtual environment, installs `pywinctl` if needed,
and forwards arguments to the companion:

**Linux / macOS:**
```bash
./window_title_companion.sh
```

**Windows:**
```bat
window_title_companion.bat
```

For Wayland or another custom title source, pass `--track-command` to either
helper as described below. To provide a separate app-name command to the
companion, pass `--app-name-command`:

```bash
./window_title_companion.sh \
  --app-name-command 'ps -p "$(kdotool getwindowpid "$(kdotool getactivewindow)")" -o comm='
```

The app-name command should print the process/binary name (for example,
`firefox`), not the window title. It is only queried when the OBS script is set
to use application/binary names.

By default, the server listens on `127.0.0.1:8765` and is reachable only from
that same PC. For a second PC, explicitly bind to a LAN interface and configure
a token:

```bash
export OBS_MOVER_TOKEN="$(python -c 'import secrets; print(secrets.token_urlsafe(32))')"
python window_title_companion.py --host 0.0.0.0 --port 8765
```

On Windows PowerShell, the token can be set similarly:

```powershell
$env:OBS_MOVER_TOKEN = (python -c "import secrets; print(secrets.token_urlsafe(32))")
python .\window_title_companion.py --host 0.0.0.0 --port 8765
```

In the OBS script settings on the streaming PC, set **Companion URL** to
`http://GAMING-PC:8765` and enter the same token. Allow inbound traffic only
from the OBS PC in the gaming PC's firewall.

The endpoint uses HTTP bearer authentication, but the built-in server does not
provide TLS. Keep it on a trusted LAN or VPN, do not port-forward it to the
Internet, and treat the token and window titles as private. HTTPS can be used
when the companion is placed behind a trusted TLS reverse proxy. A non-loopback
bind without a token is rejected. The OBS script ignores redirects so it will
not forward the token to another host. Non-loopback binds also require a token
of at least 32 characters; the examples generate one with `secrets`.

If the companion is missing, unreachable, or returns an invalid response, OBS
falls back to the configured local command for the selected mode and then
`pywinctl`. This means the OBS script can still run by itself; for a remote
game title or app name, make sure the companion is reachable.

On Wayland, a command can be used instead of `pywinctl`, for example:

```bash
python window_title_companion.py \
  --track-command 'kdotool getwindowname $(kdotool getactivewindow)'
```

## Setup 3: External Python CLI

[`OBS-recording-mover.py`](OBS-recording-mover.py) runs outside OBS and listens
to OBS WebSocket events. It does not require installing an OBS script or
changing the recording workflow inside OBS; the OBS WebSocket server just needs
to be enabled and reachable. Recent OBS releases include OBS WebSocket; enable
it in **Tools → WebSocket Server Settings** and configure its password.

If OBS and the CLI run on the same PC, no shared folder is needed. If they run
on separate PCs, the CLI must be able to access the recording path reported by
OBS—usually by mounting/sharing the recording folder—and `--translate` can map
OBS's path to the CLI PC's mount path. The window/app-name source is local to
the machine running the CLI, so running it on the gaming PC can track that
PC's game window or process, but requires both OBS WebSocket access and
recording-file access across the network.

```bash
python OBS-recording-mover.py [options]
```

Its helper launchers (`OBS-recording-mover.sh` and
`OBS-recording-mover.bat`) launch this CLI.

The CLI requires Python 3.8+ and the packages in
[`requirements.txt`](requirements.txt). Create an environment and install them:

```bash
python3 -m venv venv
venv/bin/python -m pip install -r requirements.txt
```

On Windows, use `venv\Scripts\python.exe` instead of `venv/bin/python`.
The helper launchers use this same `venv` directory and only install the
requirements when imports are missing.

Its existing options include:

| Option | Description |
| --- | --- |
| `-H`, `--host` | OBS WebSocket host (default `localhost`). |
| `-P`, `--port` | OBS WebSocket port (default `4455`). |
| `-p`, `--password` | OBS WebSocket password. |
| `-d`, `--dest_base` | Destination base directory (default `..`). |
| `-t`, `--track_interval` | Window-title sampling interval in seconds. |
| `-c`, `--track_command` | Custom local title command (useful on Wayland). |
| `--use-app-name` | Name recordings after the active process/binary instead of its window title (default: title). |
| `--use-window-title` | Switch back to window-title mode, including when app-name mode was saved in config. |
| `--app-name-command` | Separate custom command for the active process/binary name; used only with `--use-app-name`. |
| `-T`, `--translate` | JSON path-translation map. |
| `--add-translate` / `--remove-translate` | Add or remove path mappings. |
| `-S`, `--shorthand` | JSON map from sanitized titles to shorter names. |
| `--add-shorthand` / `--remove-shorthand` | Add or remove shorthand mappings. |
| `-K`, `--keywords` | JSON array of trailing renderer keywords. |
| `--add-keyword` / `--remove-keyword` | Add or remove renderer keywords. |
| `-W`, `--words` | JSON array of exact words to remove. |
| `--add-word` / `--remove-word` | Add or remove words to remove. |
| `-C`, `--check_track` | Print tracked titles without connecting to OBS. |

Example:

```bash
python OBS-recording-mover.py -p REALOBSPASS \
  -T '{"/mnt/drive/records":"/mnt/smb-share/records"}' \
  -S '{"Long-Random-Window-Title":"RandomVids"}' \
  -c 'kdotool getwindowname $(kdotool getactivewindow)'
```

For app-name mode, PyWinCtl reads the active window's app name by default. To
use a separate command instead, pass both options (the command is executed by
the local shell, so only configure one you trust):

```bash
python OBS-recording-mover.py --use-app-name \
  --app-name-command 'ps -p "$(kdotool getwindowpid "$(kdotool getactivewindow)")" -o comm='
```

Use `--use-window-title` to return to title mode after enabling app-name mode;
the selected mode and both commands are saved in the CLI config.

The CLI saves its options in the operating system's user config directory under
`OBS-recording-mover`. On POSIX systems the config file is written with
owner-only permissions because it can contain the OBS WebSocket password. The
password is not encrypted at rest; do not share the config file.
For a password that should not be saved in the config, set
`OBS_WEBSOCKET_PASSWORD`; it takes precedence over a saved password. Passing
`-p` explicitly saves that value for compatibility.

## Tests

The project tests use only the Python standard library:

```bash
python -m unittest discover -s tests -v
```
