#!/usr/bin/env python3

import argparse
import contextlib
import io
import json
import os
import platform
import re
import shutil
import subprocess
import threading
import time
from collections import defaultdict

try:
    import obsws_python as obs
except ImportError:
    obs = None

try:
    import pywinctl
except Exception:
    pywinctl = None


class Config:
    def __init__(self, args, successful_sockets=None):
        self.obs_host = args.host
        self.obs_port = args.port
        self.obs_password = args.password
        self.password_from_environment = getattr(args, "password_from_environment", False)
        self.destination_base = args.dest_base
        self.track_interval = max(1, min(60, args.track_interval))
        self.track_command = args.track_command
        self.use_app_name = getattr(args, "use_app_name", False)
        self.app_name_command = getattr(args, "app_name_command", "")
        self.check_track = args.check_track
        self.path_translate = args.translate
        self.shorthands = args.shorthand
        self.keywords = args.keywords
        self.words = args.words
        self.successful_sockets = (
            dict(successful_sockets) if isinstance(successful_sockets, dict) else {}
        )

    def to_dict(self):
        config_dict = {
            "host": self.obs_host,
            "port": self.obs_port,
            "dest_base": self.destination_base,
            "track_interval": self.track_interval,
            "track_command": self.track_command,
            "use_app_name": self.use_app_name,
            "app_name_command": self.app_name_command,
            "translate": self.path_translate,
            "shorthand": self.shorthands,
            "keywords": self.keywords,
            "words": self.words,
            "successful_sockets": self.successful_sockets,
        }
        if not self.password_from_environment:
            config_dict["password"] = self.obs_password
        return config_dict


# === Example for -T and -S ===
# -T '{"/mnt/AufnahmeSpeicher": "/home/smb/AufnahmeSpeicher/"}'
# -S '{"OBS-move-rec-python3-Konsole": "OBSmovRec-Konsole"}'
# =============================


def get_config_dir(app_name):
    config_dir = None

    if platform.system() == "Windows":
        # Windows
        appdata = os.getenv("APPDATA")
        if appdata:
            config_dir = os.path.join(appdata, app_name)
    elif platform.system() == "Darwin":  # macOS
        config_dir = os.path.join(
            os.path.expanduser("~"), "Library", "Application Support", app_name
        )

    if not config_dir:  # Linux and others
        config_dir = os.path.join(os.path.expanduser("~"), ".config", app_name)

    return config_dir


# App-specific config details
APP_NAME = "OBS-recording-mover"
CONFIG_DIR = get_config_dir(APP_NAME)
CONFIG_PATH = os.path.join(CONFIG_DIR, "mover_config.json")


# Load config if it exists
def load_config():
    if os.path.exists(CONFIG_PATH):
        try:
            with open(CONFIG_PATH, "r", encoding="utf-8") as f:
                config = json.load(f)
                return config if isinstance(config, dict) else {}
        except (OSError, ValueError) as exc:
            print(f"[WARN] Could not load config from '{CONFIG_PATH}': {exc}")
    return {}


# Save config to disk
def save_config(config_dict):
    os.makedirs(CONFIG_DIR, exist_ok=True)
    temporary_path = CONFIG_PATH + ".tmp"
    try:
        with open(temporary_path, "w", encoding="utf-8") as f:
            json.dump(config_dict, f, indent=4)
        if os.name != "nt":
            os.chmod(temporary_path, 0o600)
        os.replace(temporary_path, CONFIG_PATH)
    finally:
        if os.path.exists(temporary_path):
            os.remove(temporary_path)


# Setup argument parser with config as default
def setup_arg_parser(config_defaults, argv=None):
    parser = argparse.ArgumentParser(description="OBS Recording Mover")

    parser.add_argument(
        "-H",
        "--host",
        default=config_defaults.get("host", "localhost"),
        help="OBS WebSocket IP (default localhost)",
    )
    parser.add_argument(
        "-P",
        "--port",
        type=int,
        default=config_defaults.get("port", 4455),
        help="OBS WebSocket PORT (default 4455)",
    )
    parser.add_argument(
        "-p",
        "--password",
        default=None,
        help="OBS WebSocket password",
    )
    parser.add_argument(
        "-d",
        "--dest_base",
        default=config_defaults.get("dest_base", ".."),
        help='Where to relocate the Videos from (default "..")',
    )
    parser.add_argument(
        "-t",
        "--track_interval",
        type=int,
        default=config_defaults.get("track_interval", 1),
        help="Window tracking intervall (default 1)",
    )
    parser.add_argument(
        "-c",
        "--track_command",
        default=config_defaults.get("track_command", ""),
        help="Set a window tracking command, so wayland users can still use window tracking",
    )
    parser.add_argument(
        "--use-app-name",
        "--use_app_name",
        dest="use_app_name",
        action="store_true",
        default=config_defaults.get("use_app_name", False),
        help="Name recordings after the active application's binary instead of its window title",
    )
    parser.add_argument(
        "--use-window-title",
        "--use_window_title",
        dest="use_app_name",
        action="store_false",
        default=config_defaults.get("use_app_name", False),
        help="Use the active window title (the default)",
    )
    parser.add_argument(
        "--app-name-command",
        "--app_name_command",
        default=config_defaults.get("app_name_command", ""),
        help="Set a separate command that prints the active application's binary name",
    )
    parser.add_argument(
        "-T",
        "--translate",
        type=str,
        default=config_defaults.get("translate", {}),
        help="Path translation JSON string (replaces existing)",
    )
    parser.add_argument(
        "--add-translate",
        type=str,
        help="Add path translation mappings (JSON string)",
    )
    parser.add_argument(
        "--remove-translate",
        type=str,
        nargs="+",
        help="Remove path translation keys",
    )
    parser.add_argument(
        "-S",
        "--shorthand",
        type=str,
        default=config_defaults.get("shorthand", {}),
        help="Shorthand mapping JSON string (replaces existing)",
    )
    parser.add_argument(
        "--add-shorthand",
        type=str,
        help="Add shorthand mappings (JSON string)",
    )
    parser.add_argument(
        "--remove-shorthand",
        type=str,
        nargs="+",
        help="Remove shorthand keys",
    )
    parser.add_argument(
        "-K",
        "--keywords",
        type=str,
        default=config_defaults.get("keywords", []),
        help="Irrelevant keywords JSON array (replaces existing)",
    )
    parser.add_argument(
        "--add-keyword",
        type=str,
        nargs="+",
        help="Add keywords to filter (substring match)",
    )
    parser.add_argument(
        "--remove-keyword",
        type=str,
        nargs="+",
        help="Remove keywords from filter",
    )
    parser.add_argument(
        "-W",
        "--words",
        type=str,
        default=config_defaults.get("words", []),
        help="Exact words to remove JSON array (replaces existing)",
    )
    parser.add_argument(
        "--add-word",
        type=str,
        nargs="+",
        help="Add words to remove (exact match)",
    )
    parser.add_argument(
        "--remove-word",
        type=str,
        nargs="+",
        help="Remove words from filter",
    )
    parser.add_argument(
        "-C",
        "--check_track",
        action="store_true",
        help="Only check the active window title/app name and sanitized folder name",
    )

    args = parser.parse_args(argv)
    if args.password is None:
        environment_password = os.getenv("OBS_WEBSOCKET_PASSWORD", "")
        args.password = environment_password or config_defaults.get("password", "")
        args.password_from_environment = bool(environment_password)
    else:
        args.password_from_environment = False
    return args


class RuntimeState:
    def __init__(self):
        self.window_focus_times = defaultdict(float)
        self.focus_thread = None
        self.stop_focus_thread = threading.Event()
        self.last_output_active = None
        self.latest_output_paths = []
        self.last_output_paths = []


def get_focused_window_title():
    win = pywinctl.getActiveWindow()
    return win.title if win else "Desktop"


def get_focused_window_app_name():
    if pywinctl is None:
        raise RuntimeError("pywinctl is not available")
    win = pywinctl.getActiveWindow()
    if win is None:
        return "Desktop"

    get_app_name = getattr(win, "getAppName", None)
    if callable(get_app_name):
        app_name = get_app_name()
    else:
        get_app_name = getattr(pywinctl, "getAppName", None)
        app_name = get_app_name() if callable(get_app_name) else ""
    return str(app_name or "").strip() or "Desktop"


def extract_relevant_title(title: str, keywords: list, words: list) -> str:
    # Normalize separators
    title = str(title or "").replace("—", "-").strip()
    keywords = keywords or []
    words = words or []

    # Split by dash and clean parts
    parts = [p.strip() for p in title.split("-") if p.strip()]

    # If nothing to process, return as-is
    if parts:
        # Check last entry against keywords (substring match, case-insensitive)
        last = parts[-1].lower().replace(" ", "")
        for kw in keywords:
            kw_lower = kw.lower()
            if kw_lower in last and len(last) < len(kw_lower) + 6:
                parts.pop()
                break

    if parts:
        # Take the last list item (usually main title)
        chosen = parts[-1].strip()
    else:
        chosen = title

    # Remove exact word matches (case-insensitive)
    for word in words:
        if word:
            pattern = re.compile(r"\b{}\b".format(re.escape(str(word))), re.IGNORECASE)
            chosen = pattern.sub(" ", chosen)

    # Final cleanup: remove stray punctuation and collapse spaces
    cleaned = []
    for ch in chosen:
        if ch.isalnum() or ch in " _-":
            cleaned.append(ch)
        else:
            cleaned.append(" ")  # <-- insert space for invalid chars

    chosen = "".join(cleaned).strip()

    # Collapse whitespace into single '-' separators
    chosen = "-".join(chosen.split())

    return chosen


def safe_folder_name(title: str) -> str:
    name = "".join(
        char if char.isalnum() or char in " _-" else " " for char in str(title or "")
    )
    name = "-".join(name.split()).strip(" .-") or "Unknown"
    # Stay comfortably below common per-component filesystem byte limits.
    while len(name.encode("utf-8")) > 180:
        name = name[:-1]
    return name.rstrip(" .-") or "Unknown"


def window_tracker(config, state):
    if not config.check_track:
        if config.use_app_name:
            print("[INFO] Application-name tracking started.\n")
        else:
            print("[INFO] Window tracking started.\n")
    else:
        wait_print_cycle = 5
        tracked_kind = "active app names" if config.use_app_name else "active window titles"
        print(
            f"[INFO] Printing {tracked_kind} and times for track check with minimum interval {wait_print_cycle}s.\n"
        )

    last_title = None
    last_error = None
    print_cycle = {}
    last_time = time.monotonic()

    while not state.stop_focus_thread.is_set():
        try:
            if config.use_app_name and config.app_name_command:
                result = subprocess.run(
                    config.app_name_command,
                    shell=True,
                    capture_output=True,
                    text=True,
                    timeout=3,
                    check=False,
                )
                if result.returncode != 0:
                    raise RuntimeError(
                        "Application-name command returned exit code {}".format(
                            result.returncode
                        )
                    )
                current_title = result.stdout.strip() or "Desktop"
            elif config.use_app_name:
                current_title = get_focused_window_app_name()
            elif config.track_command:
                result = subprocess.run(
                    config.track_command,
                    shell=True,
                    capture_output=True,
                    text=True,
                    timeout=3,
                    check=False,
                )
                if result.returncode != 0:
                    raise RuntimeError(
                        "Title command returned exit code {}".format(result.returncode)
                    )
                current_title = result.stdout.strip() or "Desktop"
            else:
                current_title = get_focused_window_title()
        except Exception as exc:
            current_title = "Desktop"
            error = str(exc)
            if error != last_error:
                lookup_kind = (
                    "application-name" if config.use_app_name else "window-title"
                )
                print(f"[WARN] {lookup_kind.capitalize()} lookup failed: {error}")
            last_error = error

        now = time.monotonic()
        if state.stop_focus_thread.is_set():
            break
        if last_title is not None:
            state.window_focus_times[last_title] += max(0.0, now - last_time)

        last_title = str(current_title).strip() or "Desktop"
        last_time = now

        if config.check_track and last_title.strip():
            time_active = state.window_focus_times.get(last_title, 0.0)
            if print_cycle.get(last_title, 1) < time_active:
                print_cycle[last_title] = wait_print_cycle + print_cycle.get(
                    last_title, 1
                )
                raw_kind = "App Name" if config.use_app_name else "Title"
                print(f"[INFO] Raw {raw_kind}: {last_title}")
                sanitize(last_title, config)
                print("[INFO] Active for secs: " + str(round(time_active, 2)))
                print()

        if state.stop_focus_thread.wait(config.track_interval):
            break

    # Final update
    if last_title is not None:
        state.window_focus_times[last_title] += max(0.0, time.monotonic() - last_time)

    if config.use_app_name:
        print("[INFO] Application-name tracking stopped.")
    else:
        print("[INFO] Window tracking stopped.")


def sanitize(title: str, config: Config) -> str:
    cleaned = extract_relevant_title(title, config.keywords, config.words)

    if cleaned:
        source_kind = "Application Name" if config.use_app_name else "Window Title"
        print(f"[INFO] Sanitized {source_kind}: {cleaned}")
    if config.shorthands.get(cleaned):
        cleaned = config.shorthands[cleaned]
        print(f"[INFO] Found Short Hand Title: {cleaned}")
    return safe_folder_name(cleaned)


def path_translate(path: str, config: Config) -> str:
    norm_path = os.path.normpath(path)
    path_key = os.path.normcase(norm_path)
    for src_prefix, dst_prefix in config.path_translate.items():
        if not isinstance(src_prefix, str) or not isinstance(dst_prefix, str):
            continue
        source_key = os.path.normcase(os.path.normpath(src_prefix))
        try:
            if os.path.commonpath((path_key, source_key)) != source_key:
                continue
        except ValueError:
            continue
        relative_part = os.path.relpath(norm_path, src_prefix)
        translated = os.path.normpath(os.path.join(dst_prefix, relative_part))
        print(f"[INFO] Found Translation for: '{path}'")
        print(f"[INFO] Translating to: '{translated}'")
        return translated

    return path


def move_recording(path, window_title, config: Config):
    path = path_translate(path, config)
    if path and not os.path.isfile(path):
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline and not os.path.isfile(path):
            time.sleep(0.1)

    if not path or not os.path.isfile(path):
        print(f"[ERROR] Recording file not found: '{path}'")
        return None

    sanitized_title = sanitize(window_title, config)
    target_dir = os.path.abspath(
        os.path.join(os.path.dirname(path), config.destination_base, sanitized_title)
    )
    os.makedirs(target_dir, exist_ok=True)

    filename = os.path.basename(path)
    dest_path = os.path.join(target_dir, filename)

    try:
        if os.path.abspath(path) == os.path.abspath(dest_path):
            return dest_path
        if os.path.lexists(dest_path):
            stem, extension = os.path.splitext(filename)
            suffix = 1
            while True:
                candidate = os.path.join(
                    target_dir, "{} ({}){}".format(stem, suffix, extension)
                )
                if not os.path.lexists(candidate):
                    dest_path = candidate
                    break
                suffix += 1
        shutil.move(path, dest_path)
        print(f"[INFO] Recording moved to: '{dest_path}'")
        return dest_path
    except Exception as e:
        print(f"[ERROR] Failed to move recording: {e}")
        return None


def add_files(path, state):
    if (
        path
        and isinstance(path, str)
        and path not in state.latest_output_paths
        and path not in state.last_output_paths
    ):
        state.latest_output_paths.append(path)
        print(f"[INFO] OBS Recording file path added: '{path}'")


# === OBS EVENT HANDLERS ===


def on_record_file_changed(data, state):
    path = getattr(data, "new_output_path", None) or getattr(data, "output_path", None)
    add_files(path, state)


def on_record_state_changed(data, config, state):
    output_active = data.output_active
    add_files(getattr(data, "output_path", None), state)

    output_state = getattr(data, "output_state", "")
    if output_active == state.last_output_active or output_state in [
        "OBS_WEBSOCKET_OUTPUT_RESUMED",
        "OBS_WEBSOCKET_OUTPUT_PAUSED",
    ]:
        return  # Avoid triggering on pause/resume

    state.last_output_active = output_active

    if output_active:
        print("[OBS] Recording started.")
        state.window_focus_times.clear()
        state.stop_focus_thread = threading.Event()
        state.focus_thread = threading.Thread(
            target=window_tracker, args=(config, state), daemon=True
        )
        state.focus_thread.start()
    else:
        print("[OBS] Recording stopped.")
        state.stop_focus_thread.set()
        if state.focus_thread:
            state.focus_thread.join(timeout=4)
            if state.focus_thread.is_alive():
                print("[WARN] Window tracking did not stop promptly.")

        if state.latest_output_paths:
            if state.window_focus_times:
                dominant_window = max(
                    state.window_focus_times.items(), key=lambda x: x[1]
                )[0]
                dominant_kind = (
                    "application name" if config.use_app_name else "window title"
                )
                print(f"[INFO] Dominant {dominant_kind}: {dominant_window}")
            else:
                dominant_window = "Unknown"
                print("[WARN] No window activity tracked.")

            for output_path in state.latest_output_paths:
                move_recording(output_path, dominant_window, config)

            state.last_output_paths = list(state.latest_output_paths)
            state.latest_output_paths = []
        else:
            print("[WARN] No output path recorded from OBS.")


# === MAIN ===


def handle_config_section(
    args, config_defaults, section_name, default_value, is_list=False
):
    """
    Handles loading, adding, and removing configuration items for a specific section.
    """
    current_value = getattr(args, section_name)

    if not current_value:
        current_value = config_defaults.get(section_name, default_value)

    if isinstance(current_value, str):
        try:
            current_value = json.loads(current_value)
        except json.JSONDecodeError as e:
            print(f"[WARN] Could not parse --{section_name}: {e}")
            current_value = default_value if is_list else {}

    if is_list:
        if not isinstance(current_value, list):
            current_value = default_value
        current_value = list(current_value)
    else:
        if not isinstance(current_value, dict):
            current_value = {}

    # Add mappings/items
    add_arg_name = {
        "keywords": "add_keyword",
        "words": "add_word",
    }.get(section_name, f"add_{section_name.replace('-', '_')}")
    if hasattr(args, add_arg_name) and getattr(args, add_arg_name):
        add_items = getattr(args, add_arg_name)
        if is_list:
            for item in add_items:
                if item not in current_value:
                    current_value.append(item)
                    print(f"[INFO] Added {section_name} item: {item}")
        else:
            try:
                add_mappings = json.loads(add_items)
                if isinstance(add_mappings, dict):
                    current_value.update(add_mappings)
                    print(f"[INFO] Added {section_name} mappings: {add_mappings}")
            except json.JSONDecodeError as e:
                print(f"[WARN] Could not parse --{add_arg_name}: {e}")

    # Remove mappings/items
    remove_arg_name = {
        "keywords": "remove_keyword",
        "words": "remove_word",
    }.get(section_name, f"remove_{section_name.replace('-', '_')}")
    if hasattr(args, remove_arg_name) and getattr(args, remove_arg_name):
        remove_items = getattr(args, remove_arg_name)
        for item in remove_items:
            if is_list:
                if item in current_value:
                    current_value.remove(item)
                    print(f"[INFO] Removed {section_name} item: {item}")
            else:
                if item in current_value:
                    del current_value[item]
                    print(f"[INFO] Removed {section_name} key: {item}")

    setattr(args, section_name, current_value)
    return current_value


def connect_to_obs(config, state):
    if obs is None:
        print("[ERROR] obsws-python is not installed.")
        return None

    host_string = f"{config.obs_host}:{config.obs_port}"
    previously_connected = bool(config.successful_sockets.get(host_string))
    wait_message_printed = False

    while True:
        client = None
        try:
            with contextlib.redirect_stderr(io.StringIO()):
                client = obs.EventClient(
                    host=config.obs_host,
                    port=config.obs_port,
                    password=config.obs_password,
                )
            client.callback.register(
                lambda event: on_record_file_changed(event, state)
            )
            client.callback.register(
                lambda event: on_record_state_changed(event, config, state)
            )
            print("[INFO] Connected to OBS.")
            config.successful_sockets[host_string] = int(time.time())
            try:
                save_config(config.to_dict())
            except OSError as exc:
                print(f"[WARN] Could not save connection config: {exc}")
            return client
        except Exception as exc:
            if client is not None:
                try:
                    client.disconnect()
                except Exception:
                    pass
            if not previously_connected:
                print(f"[ERROR] Failed to connect to OBS WebSocket: {exc}")
                return None
            if not wait_message_printed:
                print("[INFO] OBS not running, waiting for OBS to become available...")
                wait_message_printed = True
            time.sleep(2)


def main(argv=None):
    config_defaults = load_config()
    args = setup_arg_parser(config_defaults, argv)

    # === Handle TRANSLATE ===
    handle_config_section(args, config_defaults, "translate", {})

    # === Handle SHORTHAND ===
    handle_config_section(args, config_defaults, "shorthand", {})

    # === Handle KEYWORDS ===
    default_keywords = [
        "vulkan",
        "direct3d",
        "opengl",
        "metal",
        "dx12",
        "dx11",
        "dx9",
    ]
    handle_config_section(
        args, config_defaults, "keywords", default_keywords, is_list=True
    )

    # === Handle WORDS ===
    default_words = ["dvd", "windows", "english"]
    handle_config_section(args, config_defaults, "words", default_words, is_list=True)

    # Create config object
    config = Config(
        args, successful_sockets=config_defaults.get("successful_sockets", {})
    )

    # Save updated config
    save_config(config.to_dict())

    if config.check_track:
        state = RuntimeState()
        print("\n[INFO] Running in Tracking Only Mode.")
        print("[INFO] Close with Ctrl+c\n")
        try:
            window_tracker(config, state)
        except KeyboardInterrupt:
            print("\n[Info] Stopping Tracking")
        except Exception as e:
            print(f"\n[Warn] Window Tracking error: {e}")
        finally:
            state.stop_focus_thread.set()
            print("\n[INFO] Exiting (Tracking Only Mode).\n")
        return 0

    print("[INFO] Connecting to OBS WebSocket...")
    state = RuntimeState()
    cl_evt = connect_to_obs(config, state)
    if cl_evt is None:
        return 1

    # Now listen normally
    try:
        print("[INFO] Listening to events...")
        while True:
            time.sleep(1)

    except KeyboardInterrupt:
        print("\n[INFO] Exiting.")
    finally:
        state.stop_focus_thread.set()
        if state.focus_thread:
            state.focus_thread.join(timeout=4)
        if cl_evt:
            try:
                cl_evt.disconnect()
            except Exception:
                pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
