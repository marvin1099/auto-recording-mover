import importlib.util
import os
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock


CLI_PATH = os.path.abspath(
    os.path.join(os.path.dirname(__file__), "..", "OBS-recording-mover.py")
)
spec = importlib.util.spec_from_file_location("obs_recording_mover_cli", CLI_PATH)
cli = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cli)


def make_config(**overrides):
    values = {
        "host": "localhost",
        "port": 4455,
        "password": "",
        "dest_base": "..",
        "track_interval": 1,
        "track_command": "",
        "check_track": False,
        "translate": {},
        "shorthand": {},
        "keywords": [],
        "words": [],
    }
    values.update(overrides)
    return cli.Config(SimpleNamespace(**values))


class LegacyCLITests(unittest.TestCase):
    def test_config_save_and_load_use_the_same_path(self):
        with tempfile.TemporaryDirectory() as config_dir:
            previous_dir, previous_path = cli.CONFIG_DIR, cli.CONFIG_PATH
            cli.CONFIG_DIR = config_dir
            cli.CONFIG_PATH = os.path.join(config_dir, "mover_config.json")
            try:
                cli.save_config({"dest_base": "captures"})
                self.assertEqual(cli.load_config(), {"dest_base": "captures"})
                if os.name != "nt":
                    self.assertEqual(os.stat(cli.CONFIG_PATH).st_mode & 0o777, 0o600)
            finally:
                cli.CONFIG_DIR, cli.CONFIG_PATH = previous_dir, previous_path

    def test_path_translation_does_not_match_prefix_siblings(self):
        config = make_config(translate={"/records": "/mounted/records"})
        self.assertEqual(
            cli.path_translate("/records/session.mkv", config),
            "/mounted/records/session.mkv",
        )
        self.assertEqual(
            cli.path_translate("/records-old/session.mkv", config),
            "/records-old/session.mkv",
        )

    def test_add_keyword_option_updates_keyword_section(self):
        args = cli.setup_arg_parser({}, ["--add-keyword", "new-renderer"])
        keywords = cli.handle_config_section(
            args,
            {},
            "keywords",
            ["vulkan", "direct3d"],
            is_list=True,
        )
        self.assertEqual(keywords, ["vulkan", "direct3d", "new-renderer"])

    def test_move_keeps_existing_recording_and_chooses_numbered_name(self):
        with tempfile.TemporaryDirectory() as recording_dir:
            target_dir = os.path.join(recording_dir, "organized", "Game")
            os.makedirs(target_dir)
            source = os.path.join(recording_dir, "capture.mkv")
            existing = os.path.join(target_dir, "capture.mkv")
            with open(source, "wb") as file:
                file.write(b"new")
            with open(existing, "wb") as file:
                file.write(b"existing")

            destination = cli.move_recording(
                source, "Game", make_config(dest_base="organized")
            )

            self.assertEqual(destination, os.path.join(target_dir, "capture (1).mkv"))
            with open(existing, "rb") as file:
                self.assertEqual(file.read(), b"existing")
            with open(destination, "rb") as file:
                self.assertEqual(file.read(), b"new")

    def test_track_interval_is_clamped_to_a_safe_range(self):
        config = make_config(track_interval=0)
        self.assertEqual(config.track_interval, 1)

    def test_password_environment_variable_is_not_saved_to_config(self):
        with mock.patch.dict(os.environ, {"OBS_WEBSOCKET_PASSWORD": "from-env"}):
            args = cli.setup_arg_parser({"password": "saved-password"}, [])
        self.assertEqual(args.password, "from-env")
        self.assertTrue(args.password_from_environment)
        self.assertNotIn("password", cli.Config(args).to_dict())

    def test_explicit_password_argument_is_saved_for_compatibility(self):
        args = cli.setup_arg_parser({}, ["--password", "explicit"])
        config_dict = cli.Config(args).to_dict()
        self.assertEqual(config_dict["password"], "explicit")
        self.assertFalse(args.password_from_environment)

    def test_check_track_mode_reaches_tracker_without_obs_dependency(self):
        with tempfile.TemporaryDirectory() as config_dir:
            previous_dir, previous_path = cli.CONFIG_DIR, cli.CONFIG_PATH
            cli.CONFIG_DIR = config_dir
            cli.CONFIG_PATH = os.path.join(config_dir, "mover_config.json")
            try:
                with mock.patch.object(cli, "window_tracker") as tracker:
                    self.assertEqual(cli.main(["--check_track"]), 0)
                tracker.assert_called_once()
                self.assertEqual(len(tracker.call_args.args), 2)
            finally:
                cli.CONFIG_DIR, cli.CONFIG_PATH = previous_dir, previous_path

    def test_first_obs_connection_failure_returns_instead_of_spinning(self):
        def fail_connection(**kwargs):
            raise OSError("OBS is not running")

        fake_obs = SimpleNamespace(EventClient=fail_connection)
        with mock.patch.object(cli, "obs", fake_obs):
            self.assertIsNone(
                cli.connect_to_obs(make_config(), cli.RuntimeState())
            )

    def test_record_state_callbacks_track_and_move_the_output(self):
        state = cli.RuntimeState()
        config = make_config()
        path = "/recordings/session.mkv"
        started = SimpleNamespace(
            output_active=True,
            output_path=path,
            output_state="OBS_WEBSOCKET_OUTPUT_STARTED",
        )
        stopped = SimpleNamespace(
            output_active=False,
            output_path=path,
            output_state="OBS_WEBSOCKET_OUTPUT_STOPPED",
        )

        with mock.patch.object(cli, "move_recording") as move:
            cli.on_record_state_changed(started, config, state)
            self.assertEqual(state.latest_output_paths, [path])
            cli.on_record_state_changed(stopped, config, state)

        move.assert_called_once()
        self.assertEqual(move.call_args.args[0], path)
        self.assertEqual(state.latest_output_paths, [])


if __name__ == "__main__":
    unittest.main()
