#!/usr/bin/env python3
"""OBS-native recording mover.

Install this file from OBS Studio's Tools -> Scripts panel. It uses only Python's
standard library; pywinctl is an optional local title and app-name source.
"""

import json
import os
import re
import shutil
import subprocess
import threading
import time
from urllib.parse import urlsplit, urlunsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

try:
    import obspython as obs
except ImportError:  # Allows the standard-library tests to import this file.
    obs = None

try:
    import pywinctl
except Exception:
    pywinctl = None


DEFAULT_KEYWORDS = ["vulkan", "direct3d", "opengl", "metal", "dx12", "dx11", "dx9"]
DEFAULT_WORDS = ["dvd", "windows", "english"]
COMPANION_ENDPOINT = "/v1/window-title"
COMPANION_APP_NAME_ENDPOINT = "/v1/window-app-name"
MAX_COMPANION_RESPONSE = 16384


def extract_relevant_title(title, keywords=None, words=None):
    """Reduce common application-title decorations to a useful game name."""
    title = str(title or "").replace("—", "-").strip()
    keywords = DEFAULT_KEYWORDS if keywords is None else keywords
    words = DEFAULT_WORDS if words is None else words

    parts = [part.strip() for part in title.split("-") if part.strip()]
    if parts:
        last = parts[-1].lower().replace(" ", "")
        for keyword in keywords:
            keyword = str(keyword).lower()
            if keyword and keyword in last and len(last) < len(keyword) + 6:
                parts.pop()
                break

    chosen = parts[-1] if parts else title
    for word in words:
        word = str(word)
        if word:
            chosen = re.sub(r"\b{}\b".format(re.escape(word)), " ", chosen, flags=re.I)

    chosen = "".join(
        char if char.isalnum() or char in " _-" else " " for char in chosen
    )
    return "-".join(chosen.split())


def safe_folder_name(title):
    """Ensure a title or shorthand value is exactly one safe path component."""
    name = "".join(
        char if char.isalnum() or char in " _-" else " " for char in str(title or "")
    )
    name = "-".join(name.split()).strip(" .-")
    while len(name.encode("utf-8")) > 180:
        name = name[:-1]
    name = name.rstrip(" .-")
    return name or "Unknown"


def companion_url(base_url, endpoint=COMPANION_ENDPOINT):
    """Build a companion endpoint URL from its configured server base URL."""
    parsed = urlsplit(str(base_url or "").strip())
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ValueError("Companion URL must start with http:// or https://")
    if parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise ValueError("Companion URL must not contain credentials, query, or fragment")
    return urlunsplit(
        (
            parsed.scheme,
            parsed.netloc,
            parsed.path.rstrip("/") + endpoint,
            "",
            "",
        )
    )


class _NoRedirect(HTTPRedirectHandler):
    """Do not forward a configured bearer token to a redirected host."""

    def redirect_request(self, request, file_pointer, code, message, headers, url):
        return None


def _fetch_companion_value(base_url, token, timeout, endpoint, field):
    value_label = "application name" if field == "app_name" else "title"
    request = Request(
        companion_url(base_url, endpoint), headers={"Accept": "application/json"}
    )
    if token:
        request.add_header("Authorization", "Bearer " + str(token))

    opener = build_opener(_NoRedirect())
    try:
        response = opener.open(request, timeout=timeout)
    except Exception as exc:
        raise RuntimeError("Companion {} request failed".format(value_label)) from exc

    try:
        with response:
            payload = response.read(MAX_COMPANION_RESPONSE + 1)
    except Exception as exc:
        raise RuntimeError(
            "Companion {} response could not be read".format(value_label)
        ) from exc
    if len(payload) > MAX_COMPANION_RESPONSE:
        raise ValueError("Companion response is too large")
    try:
        data = json.loads(payload.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise ValueError("Companion returned invalid JSON") from exc
    if not isinstance(data, dict) or not isinstance(data.get(field), str):
        raise ValueError(
            "Companion response did not contain {}".format(value_label)
        )
    value = data[field].strip()[:4096]
    if not value:
        raise ValueError("Companion returned an empty {}".format(value_label))
    return value


def fetch_companion_title(base_url, token="", timeout=1.0):
    """Read one authenticated title response from the optional companion."""
    return _fetch_companion_value(
        base_url, token, timeout, COMPANION_ENDPOINT, "title"
    )


def fetch_companion_app_name(base_url, token="", timeout=1.0):
    """Read one authenticated process-name response from the optional companion."""
    return _fetch_companion_value(
        base_url, token, timeout, COMPANION_APP_NAME_ENDPOINT, "app_name"
    )


def _read_setting(settings, name, default=""):
    if isinstance(settings, dict):
        return settings.get(name, default)
    if obs is None:
        return default
    return obs.obs_data_get_string(settings, name)


def _read_int_setting(settings, name, default):
    if isinstance(settings, dict):
        try:
            return int(settings.get(name, default))
        except (TypeError, ValueError):
            return default
    if obs is None:
        return default
    return int(obs.obs_data_get_int(settings, name))


def _read_bool_setting(settings, name, default=False):
    if isinstance(settings, dict):
        value = settings.get(name, default)
        if isinstance(value, str):
            return value.strip().lower() in ("1", "true", "yes", "on")
        return bool(value)
    if obs is None:
        return default
    return bool(obs.obs_data_get_bool(settings, name))


def _parse_json_setting(value, expected_type, default, name, log):
    try:
        parsed = json.loads(value) if isinstance(value, str) else value
        if isinstance(parsed, expected_type):
            return parsed
    except (TypeError, ValueError):
        pass
    log("Invalid {} JSON; using defaults.".format(name), warning=True)
    return default


class RecordingMover:
    def __init__(
        self, obs_api=None, local_title_provider=None, local_app_name_provider=None
    ):
        self.obs_api = obs_api
        self.local_title_provider = local_title_provider
        self.local_app_name_provider = local_app_name_provider
        self.destination_base = ".."
        self.track_interval = 1
        self.track_command = ""
        self.use_app_name = False
        self.app_name_command = ""
        self.companion_url = ""
        self.companion_token = ""
        self.path_translate = {}
        self.shorthands = {}
        self.keywords = list(DEFAULT_KEYWORDS)
        self.words = list(DEFAULT_WORDS)
        self.focus_times = {}
        self.recording_active = False
        self.is_paused = False
        self.last_title = None
        self.last_sample_time = None
        self._recording_started_at = None
        self._state_lock = threading.Lock()
        self._tracking_stop = None
        self._tracking_wakeup = None
        self._tracking_thread = None
        self._move_threads = []
        self._remote_unavailable = False
        self._local_unavailable = False
        self._local_app_name_unavailable = False

    def log(self, message, warning=False):
        if self.obs_api is None:
            return
        level = self.obs_api.LOG_WARNING if warning else self.obs_api.LOG_INFO
        self.obs_api.script_log(level, "[Recording Mover] " + message)

    def update_settings(self, settings):
        self.destination_base = str(_read_setting(settings, "dest_base", "..") or "..")
        self.track_interval = max(
            1, min(60, _read_int_setting(settings, "track_interval", 1))
        )
        self.track_command = str(_read_setting(settings, "track_command", "") or "").strip()
        self.use_app_name = _read_bool_setting(settings, "use_app_name", False)
        self.app_name_command = str(
            _read_setting(settings, "app_name_command", "") or ""
        ).strip()
        self.companion_url = str(_read_setting(settings, "companion_url", "") or "").strip()
        self.companion_token = str(_read_setting(settings, "companion_token", "") or "")
        self.path_translate = _parse_json_setting(
            _read_setting(settings, "translate", "{}"),
            dict,
            {},
            "path translation",
            self.log,
        )
        self.shorthands = _parse_json_setting(
            _read_setting(settings, "shorthand", "{}"),
            dict,
            {},
            "shorthand",
            self.log,
        )
        self.keywords = _parse_json_setting(
            _read_setting(settings, "keywords", json.dumps(DEFAULT_KEYWORDS)),
            list,
            list(DEFAULT_KEYWORDS),
            "keywords",
            self.log,
        )
        self.words = _parse_json_setting(
            _read_setting(settings, "words", json.dumps(DEFAULT_WORDS)),
            list,
            list(DEFAULT_WORDS),
            "words",
            self.log,
        )
    def stop_tracking(self):
        with self._state_lock:
            self.recording_active = False
            if self._tracking_stop is not None:
                self._tracking_stop.set()
            if self._tracking_wakeup is not None:
                self._tracking_wakeup.set()

    def wait_for_moves(self, timeout=5.0):
        deadline = time.monotonic() + timeout
        for thread in list(self._move_threads):
            thread.join(max(0.0, deadline - time.monotonic()))
        pending = sum(thread.is_alive() for thread in self._move_threads)
        if pending:
            self.log(
                "{} recording move(s) are still running; the original file should "
                "remain if a cross-volume copy is interrupted.".format(pending),
                warning=True,
            )
        return pending == 0

    def _get_local_title(self):
        if self.local_title_provider is not None:
            title = self.local_title_provider()
            return str(title or "Desktop").strip() or "Desktop"

        if self.track_command:
            try:
                result = subprocess.run(
                    self.track_command,
                    shell=True,
                    capture_output=True,
                    text=True,
                    timeout=max(2, self.track_interval + 1),
                    check=False,
                )
                if result.returncode == 0 and result.stdout.strip():
                    return result.stdout.strip()[:4096]
                raise RuntimeError("Window-title command returned no title")
            except Exception:
                if not self._local_unavailable:
                    self.log("Local title command failed; trying pywinctl.", warning=True)
                    self._local_unavailable = True

        if pywinctl is not None:
            try:
                window = pywinctl.getActiveWindow()
                return (window.title if window else "") or "Desktop"
            except Exception:
                if not self._local_unavailable:
                    self.log("Local window-title lookup failed.", warning=True)
                    self._local_unavailable = True

        return "Desktop"

    def _get_local_app_name(self):
        if self.local_app_name_provider is not None:
            app_name = self.local_app_name_provider()
            return str(app_name or "Desktop").strip() or "Desktop"

        if self.app_name_command:
            try:
                result = subprocess.run(
                    self.app_name_command,
                    shell=True,
                    capture_output=True,
                    text=True,
                    timeout=max(2, self.track_interval + 1),
                    check=False,
                )
                if result.returncode == 0 and result.stdout.strip():
                    return result.stdout.strip()[:4096]
                raise RuntimeError("Application-name command returned no name")
            except Exception:
                if not self._local_app_name_unavailable:
                    self.log(
                        "Local application-name command failed; trying pywinctl.",
                        warning=True,
                    )
                    self._local_app_name_unavailable = True

        if pywinctl is not None:
            try:
                window = pywinctl.getActiveWindow()
                if window is None:
                    return "Desktop"
                get_app_name = getattr(window, "getAppName", None)
                if callable(get_app_name):
                    app_name = get_app_name()
                else:
                    get_app_name = getattr(pywinctl, "getAppName", None)
                    app_name = get_app_name() if callable(get_app_name) else ""
                return str(app_name or "Desktop").strip() or "Desktop"
            except Exception:
                if not self._local_app_name_unavailable:
                    self.log(
                        "Local application-name lookup failed.", warning=True
                    )
                    self._local_app_name_unavailable = True

        return "Desktop"

    def get_window_title(self):
        if self.companion_url:
            try:
                fetch_value = (
                    fetch_companion_app_name
                    if self.use_app_name
                    else fetch_companion_title
                )
                value = fetch_value(
                    self.companion_url,
                    self.companion_token,
                    timeout=min(1.0, max(0.25, self.track_interval / 2.0)),
                )
                if self._remote_unavailable:
                    self.log("Companion tracking is available again.")
                self._remote_unavailable = False
                return value
            except (RuntimeError, ValueError) as exc:
                if not self._remote_unavailable:
                    self.log(
                        "{}; using local tracking.".format(exc), warning=True
                    )
                self._remote_unavailable = True
        return self._get_local_app_name() if self.use_app_name else self._get_local_title()

    def _sample_title(self, now=None, title=None):
        now = time.monotonic() if now is None else now
        title = self.get_window_title() if title is None else title
        title = str(title or "Desktop").strip() or "Desktop"
        if self.last_title is None:
            self.last_title = title
            if self.last_sample_time is None:
                self.last_sample_time = (
                    now
                    if self._recording_started_at is None
                    else self._recording_started_at
                )
            return title
        if self.last_sample_time is not None:
            elapsed = max(0.0, now - self.last_sample_time)
            self.focus_times[self.last_title] = (
                self.focus_times.get(self.last_title, 0.0) + elapsed
            )
        self.last_title = title
        self.last_sample_time = now
        return title

    def recording_started(self, now=None, title=None):
        now = time.monotonic() if now is None else now
        with self._state_lock:
            if self.recording_active:
                return
            self.focus_times.clear()
            self.recording_active = True
            self.is_paused = False
            self.last_title = None
            self.last_sample_time = now
            self._recording_started_at = now
            stop_event = threading.Event()
            wakeup_event = threading.Event()
            self._tracking_stop = stop_event
            self._tracking_wakeup = wakeup_event
            if title is not None:
                self._sample_title(now=now, title=title)
                thread = None
            else:
                thread = threading.Thread(
                    target=self._track_titles,
                    args=(stop_event, wakeup_event),
                    name="OBS recording window-title tracker",
                    daemon=True,
                )
                self._tracking_thread = thread
        if thread is not None:
            thread.start()
        self.log("Recording started.")

    def recording_paused(self, now=None):
        now = time.monotonic() if now is None else now
        with self._state_lock:
            if not self.recording_active or self.is_paused:
                return
            if self.last_sample_time is not None:
                elapsed = max(0.0, now - self.last_sample_time)
                title = self.last_title or "Unknown"
                self.focus_times[title] = self.focus_times.get(title, 0.0) + elapsed
            self.last_sample_time = None
            self.is_paused = True
            if self._tracking_wakeup is not None:
                self._tracking_wakeup.set()
        self.log("Recording paused; title tracking suspended.")

    def recording_resumed(self, now=None, title=None):
        now = time.monotonic() if now is None else now
        with self._state_lock:
            if not self.recording_active or not self.is_paused:
                return
            self.is_paused = False
            if title is not None:
                self._sample_title(now=now, title=title)
            else:
                self.last_sample_time = now
            if self._tracking_wakeup is not None:
                self._tracking_wakeup.set()
        self.log("Recording resumed.")

    def _track_titles(self, stop_event, wakeup_event):
        while not stop_event.is_set():
            with self._state_lock:
                if not self.recording_active or self._tracking_stop is not stop_event:
                    return
                paused = self.is_paused
                wakeup_event.clear()
            if paused:
                wakeup_event.wait()
                continue
            try:
                title = self.get_window_title()
            except Exception:
                self.log("Window/app-name lookup failed; using Desktop.", warning=True)
                title = "Desktop"
            now = time.monotonic()
            with self._state_lock:
                if not self.recording_active or self._tracking_stop is not stop_event:
                    return
                if not self.is_paused:
                    self._sample_title(now=now, title=title)
            wakeup_event.wait(self.track_interval)

    def recording_stopped(self, path, now=None, title=None):
        now = time.monotonic() if now is None else now
        with self._state_lock:
            if not self.recording_active:
                return "Unknown"
            if title is not None and not self.is_paused:
                self._sample_title(now=now, title=title)
            if self.last_sample_time is not None:
                elapsed = max(0.0, now - self.last_sample_time)
                current_title = self.last_title or "Unknown"
                self.focus_times[current_title] = (
                    self.focus_times.get(current_title, 0.0) + elapsed
                )
            self.recording_active = False
            self.is_paused = False
            if self._tracking_stop is not None:
                self._tracking_stop.set()
            if self._tracking_wakeup is not None:
                self._tracking_wakeup.set()
            dominant_title = (
                max(self.focus_times, key=self.focus_times.get)
                if self.focus_times
                else "Unknown"
            )
        self.log("Recording stopped; dominant name: {}.".format(dominant_title))
        if path:
            self._move_threads = [
                thread for thread in self._move_threads if thread.is_alive()
            ]
            thread = threading.Thread(
                target=self.move_recording,
                args=(path, dominant_title),
                name="OBS recording mover",
                daemon=True,
            )
            self._move_threads.append(thread)
            thread.start()
        else:
            self.log("OBS did not provide the last recording path.", warning=True)
        self.last_title = None
        self.last_sample_time = None
        return dominant_title

    def sanitize_title(self, title):
        cleaned = extract_relevant_title(title, self.keywords, self.words)
        if cleaned:
            self.log("Sanitized window title: {}".format(cleaned))
        shorthand = self.shorthands.get(cleaned)
        if shorthand:
            cleaned = str(shorthand)
            self.log("Using shorthand title: {}".format(cleaned))
        return safe_folder_name(cleaned)

    def translate_path(self, path):
        path = os.path.normpath(path)
        for source, destination in self.path_translate.items():
            if not isinstance(source, str) or not isinstance(destination, str):
                continue
            source_path = os.path.normcase(os.path.normpath(source))
            path_key = os.path.normcase(path)
            try:
                if os.path.commonpath((path_key, source_path)) != source_path:
                    continue
            except ValueError:
                continue
            relative = os.path.relpath(path, source)
            return os.path.normpath(os.path.join(destination, relative))
        return path

    def move_recording(self, path, window_title):
        path = self.translate_path(str(path))
        if path and not os.path.isfile(path):
            deadline = time.monotonic() + 3.0
            while time.monotonic() < deadline and not os.path.isfile(path):
                time.sleep(0.1)
        if not path or not os.path.isfile(path):
            self.log("Recording file not found: {!r}".format(path), warning=True)
            return None

        folder = self.sanitize_title(window_title)
        target_dir = os.path.abspath(
            os.path.join(os.path.dirname(path), self.destination_base, folder)
        )
        destination = os.path.join(target_dir, os.path.basename(path))
        if os.path.abspath(path) == os.path.abspath(destination):
            self.log("Recording is already in its destination folder.")
            return destination

        try:
            os.makedirs(target_dir, exist_ok=True)
            if os.path.lexists(destination):
                stem, extension = os.path.splitext(os.path.basename(destination))
                suffix = 1
                while True:
                    candidate = os.path.join(
                        target_dir, "{} ({}){}".format(stem, suffix, extension)
                    )
                    if not os.path.lexists(candidate):
                        destination = candidate
                        break
                    suffix += 1
            moved_to = shutil.move(path, destination)
            self.log("Recording moved to: {!r}".format(moved_to))
            return moved_to
        except Exception as exc:
            self.log("Failed to move recording: {}".format(exc), warning=True)
            return None

    def on_frontend_event(self, event):
        if self.obs_api is None:
            return
        if event == self.obs_api.OBS_FRONTEND_EVENT_RECORDING_STARTED:
            self.recording_started()
        elif event == self.obs_api.OBS_FRONTEND_EVENT_RECORDING_STOPPED:
            try:
                path = self.obs_api.obs_frontend_get_last_recording()
            except Exception as exc:
                self.log("Could not read the last recording path: {}".format(exc), warning=True)
                path = None
            self.recording_stopped(path)
        elif event == getattr(
            self.obs_api, "OBS_FRONTEND_EVENT_RECORDING_PAUSED", None
        ):
            self.recording_paused()
        elif event == getattr(
            self.obs_api, "OBS_FRONTEND_EVENT_RECORDING_UNPAUSED", None
        ):
            self.recording_resumed()


_mover = None


def script_description():
    return (
        "Moves each completed OBS recording into a folder named after its dominant "
        "active-window title or application name. The remote companion is optional."
    )


def script_defaults(settings):
    if obs is None:
        return
    obs.obs_data_set_default_string(settings, "dest_base", "..")
    obs.obs_data_set_default_int(settings, "track_interval", 1)
    obs.obs_data_set_default_string(settings, "track_command", "")
    obs.obs_data_set_default_bool(settings, "use_app_name", False)
    obs.obs_data_set_default_string(settings, "app_name_command", "")
    obs.obs_data_set_default_string(settings, "companion_url", "")
    obs.obs_data_set_default_string(settings, "companion_token", "")
    obs.obs_data_set_default_string(settings, "translate", "{}")
    obs.obs_data_set_default_string(settings, "shorthand", "{}")
    obs.obs_data_set_default_string(settings, "keywords", json.dumps(DEFAULT_KEYWORDS))
    obs.obs_data_set_default_string(settings, "words", json.dumps(DEFAULT_WORDS))


def script_properties():
    if obs is None:
        return None
    properties = obs.obs_properties_create()
    obs.obs_properties_add_text(
        properties, "dest_base", "Destination base (relative to recording)", obs.OBS_TEXT_DEFAULT
    )
    obs.obs_properties_add_int(
        properties, "track_interval", "Title polling interval (seconds)", 1, 60, 1
    )
    obs.obs_properties_add_text(
        properties,
        "track_command",
        "Local title command (optional)",
        obs.OBS_TEXT_DEFAULT,
    )
    obs.obs_properties_add_bool(
        properties,
        "use_app_name",
        "Use application/binary name instead of window title",
    )
    obs.obs_properties_add_text(
        properties,
        "app_name_command",
        "Local application-name command (optional)",
        obs.OBS_TEXT_DEFAULT,
    )
    obs.obs_properties_add_text(
        properties,
        "companion_url",
        "Optional companion base URL",
        obs.OBS_TEXT_DEFAULT,
    )
    obs.obs_properties_add_text(
        properties,
        "companion_token",
        "Companion bearer token",
        obs.OBS_TEXT_PASSWORD,
    )
    obs.obs_properties_add_text(
        properties, "translate", "Path translation JSON", obs.OBS_TEXT_MULTILINE
    )
    obs.obs_properties_add_text(
        properties, "shorthand", "Title shorthand JSON", obs.OBS_TEXT_MULTILINE
    )
    obs.obs_properties_add_text(
        properties, "keywords", "Trailing renderer keywords JSON", obs.OBS_TEXT_MULTILINE
    )
    obs.obs_properties_add_text(
        properties, "words", "Words to remove JSON", obs.OBS_TEXT_MULTILINE
    )
    return properties


def script_update(settings):
    if _mover is not None:
        _mover.update_settings(settings)


def _frontend_event_callback(event):
    if _mover is not None:
        _mover.on_frontend_event(event)


def script_load(settings):
    global _mover
    if obs is None:
        return
    _mover = RecordingMover(obs_api=obs)
    _mover.update_settings(settings)
    obs.obs_frontend_add_event_callback(_frontend_event_callback)
    _mover.log("Loaded. Local title tracking remains available without the companion.")


def script_unload():
    global _mover
    mover = _mover
    if mover is not None:
        mover.stop_tracking()
        mover.wait_for_moves()
        if obs is not None and hasattr(obs, "obs_frontend_remove_event_callback"):
            obs.obs_frontend_remove_event_callback(_frontend_event_callback)
        mover.obs_api = None
    _mover = None


if __name__ == "__main__":
    raise SystemExit(
        "Load obs_recording_mover.py from OBS Studio's Tools -> Scripts panel."
    )
