import json
import threading
import unittest
from types import SimpleNamespace
from unittest import mock
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import obs_recording_mover
import window_title_companion as companion


class StubProvider:
    def __init__(self, title="Game Window"):
        self.title = title

    def get_title(self):
        return self.title

    def get_app_name(self):
        return "game-binary"


class BrokenProvider:
    def get_title(self):
        raise RuntimeError("private error detail")


class CompanionTests(unittest.TestCase):
    def start_server(self, token=""):
        server = companion.create_server(
            "127.0.0.1", 0, StubProvider(), token=token
        )
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return "http://127.0.0.1:{}{}".format(server.server_port, companion.ENDPOINT)

    def test_loopback_server_exposes_read_only_title_json(self):
        url = self.start_server()
        with urlopen(url, timeout=2) as response:
            self.assertEqual(response.status, 200)
            self.assertEqual(response.headers["Cache-Control"], "no-store")
            self.assertEqual(json.load(response), {"title": "Game Window"})

    def test_companion_exposes_active_app_name_separately(self):
        url = self.start_server().replace(companion.ENDPOINT, companion.APP_NAME_ENDPOINT)
        with urlopen(url, timeout=2) as response:
            self.assertEqual(json.load(response), {"app_name": "game-binary"})

    def test_companion_app_name_command_is_used_when_configured(self):
        provider = companion.WindowTitleProvider(app_name_command="print-app-name")
        result = SimpleNamespace(returncode=0, stdout="game-binary\n")
        with mock.patch.object(
            companion.subprocess, "run", return_value=result
        ) as run:
            self.assertEqual(provider.get_app_name(), "game-binary")
        self.assertEqual(run.call_args.args[0], "print-app-name")

    def test_token_is_required_for_authenticated_endpoint(self):
        url = self.start_server(token="local-secret")
        with self.assertRaises(HTTPError) as error:
            urlopen(url, timeout=2)
        self.assertEqual(error.exception.code, 401)
        error.exception.close()

        request = Request(url, headers={"Authorization": "Bearer local-secret"})
        with urlopen(request, timeout=2) as response:
            self.assertEqual(json.load(response), {"title": "Game Window"})

    def test_obs_script_reads_title_from_authenticated_companion(self):
        url = self.start_server(token="local-secret")
        base_url = url.rsplit(companion.ENDPOINT, 1)[0]
        self.assertEqual(
            obs_recording_mover.fetch_companion_title(base_url, "local-secret"),
            "Game Window",
        )

    def test_obs_script_reads_app_name_from_authenticated_companion(self):
        url = self.start_server(token="local-secret")
        base_url = url.rsplit(companion.ENDPOINT, 1)[0]
        self.assertEqual(
            obs_recording_mover.fetch_companion_app_name(base_url, "local-secret"),
            "game-binary",
        )

    def test_external_bind_requires_token(self):
        with self.assertRaises(ValueError):
            companion.create_server("0.0.0.0", 0, StubProvider())
        with self.assertRaises(ValueError):
            companion.create_server(
                "0.0.0.0", 0, StubProvider(), token="too-short"
            )
        server = companion.create_server(
            "0.0.0.0", 0, StubProvider(), token="x" * 32
        )
        server.server_close()

    def test_only_exact_title_endpoint_is_exposed(self):
        url = self.start_server().replace(companion.ENDPOINT, "/")
        with self.assertRaises(HTTPError) as error:
            urlopen(url, timeout=2)
        self.assertEqual(error.exception.code, 404)
        error.exception.close()

    def test_provider_failure_returns_generic_unavailable_response(self):
        server = companion.create_server("127.0.0.1", 0, BrokenProvider())
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        url = "http://127.0.0.1:{}{}".format(server.server_port, companion.ENDPOINT)

        with self.assertRaises(HTTPError) as error:
            urlopen(url, timeout=2)
        self.assertEqual(error.exception.code, 503)
        self.assertEqual(json.load(error.exception), {"error": "title_unavailable"})
        error.exception.close()


if __name__ == "__main__":
    unittest.main()
