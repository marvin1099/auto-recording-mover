#!/usr/bin/env python3
"""Optional read-only window-title and app-name server for OBS Recording Mover."""

import argparse
import hmac
import http.server
import ipaddress
import json
import os
import subprocess
import sys
import threading

try:
    import pywinctl
except Exception:
    pywinctl = None


ENDPOINT = "/v1/window-title"
APP_NAME_ENDPOINT = "/v1/window-app-name"
MAX_TITLE_LENGTH = 4096


def is_loopback_bind(host):
    if str(host).lower() == "localhost":
        return True
    try:
        return ipaddress.ip_address(str(host).split("%", 1)[0]).is_loopback
    except ValueError:
        # Hostnames other than localhost are treated as externally reachable.
        return False


class WindowTitleProvider:
    def __init__(self, track_command="", app_name_command=""):
        self.track_command = str(track_command or "").strip()
        self.app_name_command = str(app_name_command or "").strip()
        self._lock = threading.Lock()

    def get_title(self):
        with self._lock:
            if self.track_command:
                result = subprocess.run(
                    self.track_command,
                    shell=True,
                    capture_output=True,
                    text=True,
                    timeout=3,
                    check=False,
                )
                if result.returncode == 0 and result.stdout.strip():
                    return result.stdout.strip()[:MAX_TITLE_LENGTH]
                raise RuntimeError("Window-title command returned no title")

            if pywinctl is None:
                raise RuntimeError(
                    "pywinctl is not installed; install it or set --track-command"
                )
            window = pywinctl.getActiveWindow()
            title = (window.title if window else "") or "Desktop"
            return str(title).strip()[:MAX_TITLE_LENGTH] or "Desktop"

    def get_app_name(self):
        with self._lock:
            if self.app_name_command:
                result = subprocess.run(
                    self.app_name_command,
                    shell=True,
                    capture_output=True,
                    text=True,
                    timeout=3,
                    check=False,
                )
                if result.returncode == 0 and result.stdout.strip():
                    return result.stdout.strip()[:MAX_TITLE_LENGTH]
                raise RuntimeError("Application-name command returned no name")

            if pywinctl is None:
                raise RuntimeError(
                    "pywinctl is not installed; install it or set --app-name-command"
                )
            window = pywinctl.getActiveWindow()
            if window is None:
                return "Desktop"
            get_app_name = getattr(window, "getAppName", None)
            if callable(get_app_name):
                app_name = get_app_name()
            else:
                get_app_name = getattr(pywinctl, "getAppName", None)
                app_name = get_app_name() if callable(get_app_name) else ""
            return str(app_name or "Desktop").strip()[:MAX_TITLE_LENGTH] or "Desktop"

class TitleRequestHandler(http.server.BaseHTTPRequestHandler):
    server_version = "OBSRecordingMover/1"

    def log_message(self, format_string, *args):
        # Avoid writing active title data (or credentials) to access logs.
        return

    def _send_json(self, status, payload, extra_headers=None):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        if extra_headers:
            for name, value in extra_headers.items():
                self.send_header(name, value)
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        endpoint = self.path.split("?", 1)[0]
        if endpoint == ENDPOINT:
            field = "title"
            get_value = self.server.title_provider.get_title
        elif endpoint == APP_NAME_ENDPOINT:
            field = "app_name"
            get_value = self.server.title_provider.get_app_name
        else:
            self._send_json(404, {"error": "not_found"})
            return

        token = self.server.auth_token
        if token:
            supplied = self.headers.get("Authorization", "")
            expected = "Bearer " + token
            if not hmac.compare_digest(
                supplied.encode("utf-8"), expected.encode("utf-8")
            ):
                self._send_json(
                    401,
                    {"error": "unauthorized"},
                    {"WWW-Authenticate": "Bearer"},
                )
                return

        try:
            value = get_value()
        except Exception:
            error = (
                "app_name_unavailable"
                if field == "app_name"
                else "title_unavailable"
            )
            self._send_json(503, {"error": error})
            return
        self._send_json(200, {field: str(value)[:MAX_TITLE_LENGTH]})


class TitleHTTPServer(http.server.ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, address, title_provider, auth_token=""):
        self.title_provider = title_provider
        self.auth_token = str(auth_token or "")
        super().__init__(address, TitleRequestHandler)


def create_server(host, port, title_provider, token=""):
    if not is_loopback_bind(host):
        if not token:
            raise ValueError("A bearer token is required when binding beyond loopback")
        if len(str(token)) < 32:
            raise ValueError(
                "The bearer token must be at least 32 characters for a non-loopback bind"
            )
    return TitleHTTPServer((host, port), title_provider, auth_token=token)


def build_argument_parser():
    parser = argparse.ArgumentParser(
        description="Serve active window titles and app names to the OBS script."
    )
    parser.add_argument("--host", default="127.0.0.1", help="Bind address (default: loopback)")
    parser.add_argument("--port", type=int, default=8765, help="HTTP port (default: 8765)")
    parser.add_argument(
        "--token",
        default=os.environ.get("OBS_MOVER_TOKEN", ""),
        help="Bearer token; OBS_MOVER_TOKEN may be used instead",
    )
    parser.add_argument(
        "--track-command",
        default="",
        help="Optional trusted command that prints the active window title",
    )
    parser.add_argument(
        "--app-name-command",
        default="",
        help="Optional trusted command that prints the active application's binary name",
    )
    return parser


def main(argv=None):
    parser = build_argument_parser()
    args = parser.parse_args(argv)
    try:
        server = create_server(
            args.host,
            args.port,
            WindowTitleProvider(args.track_command, args.app_name_command),
            token=args.token,
        )
    except (OSError, ValueError) as exc:
        parser.error(str(exc))

    if pywinctl is None and not args.track_command:
        print(
            "Warning: pywinctl is unavailable; title requests will return 503. "
            "Install pywinctl or use --track-command.",
            file=sys.stderr,
        )
    if pywinctl is None and not args.app_name_command:
        print(
            "Warning: pywinctl is unavailable; app-name requests will return 503. "
            "Install pywinctl or use --app-name-command.",
            file=sys.stderr,
        )
    print(
        "Serving read-only window information on http://{}:{}{}".format(
            args.host, server.server_port, ENDPOINT
        )
    )
    if not is_loopback_bind(args.host):
        print("Remote access is token-authenticated; use a trusted LAN or VPN.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping companion.")
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
