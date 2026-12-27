import os
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

import obs_recording_mover as mover_module


class RecordingMoverTests(unittest.TestCase):
    def test_title_cleanup_drops_renderer_suffix_and_words(self):
        self.assertEqual(
            mover_module.extract_relevant_title(
                "Capture - Cool Game - Vulkan", words=["windows"]
            ),
            "Cool-Game",
        )

    def test_shorthand_is_reduced_to_a_single_safe_folder_name(self):
        mover = mover_module.RecordingMover()
        mover.shorthands = {"Cool-Game": "../../unsafe/name"}
        self.assertEqual(mover.sanitize_title("Cool Game"), "unsafe-name")

    def test_long_folder_names_are_limited_by_utf8_bytes(self):
        name = mover_module.safe_folder_name("界" * 200)
        self.assertLessEqual(len(name.encode("utf-8")), 180)

    def test_companion_url_appends_fixed_endpoint_and_rejects_bad_input(self):
        self.assertEqual(
            mover_module.companion_url("http://gaming-pc:8765/"),
            "http://gaming-pc:8765/v1/window-title",
        )
        with self.assertRaises(ValueError):
            mover_module.companion_url("file:///etc/passwd")
        with self.assertRaises(ValueError):
            mover_module.companion_url("http://user:pass@gaming-pc:8765")

    def test_dominant_title_uses_elapsed_recording_time(self):
        mover = mover_module.RecordingMover()
        mover.recording_started(now=10, title="Game")
        mover._sample_title(now=14, title="Browser")
        dominant = mover.recording_stopped(None, now=16, title="Browser")
        self.assertEqual(dominant, "Game")
        self.assertEqual(mover.focus_times["Game"], 4)
        self.assertEqual(mover.focus_times["Browser"], 2)

    def test_paused_time_is_excluded_from_dominant_title(self):
        mover = mover_module.RecordingMover()
        mover.recording_started(now=10, title="Game")
        mover.recording_paused(now=14)
        mover.recording_resumed(now=30, title="Kate")

        dominant = mover.recording_stopped(None, now=32, title="Kate")

        self.assertEqual(dominant, "Game")
        self.assertEqual(mover.focus_times["Game"], 4)
        self.assertEqual(mover.focus_times["Kate"], 2)
        self.assertNotIn("Dolphin", mover.focus_times)

    def test_recording_is_moved_under_sanitized_title(self):
        with tempfile.TemporaryDirectory() as recording_dir:
            source = os.path.join(recording_dir, "capture.mkv")
            with open(source, "wb") as recording:
                recording.write(b"recording")

            mover = mover_module.RecordingMover()
            mover.destination_base = "organized"
            destination = mover.move_recording(source, "Game: Name")

            self.assertEqual(
                destination,
                os.path.join(recording_dir, "organized", "Game-Name", "capture.mkv"),
            )
            self.assertFalse(os.path.exists(source))
            self.assertTrue(os.path.isfile(destination))

    def test_move_does_not_overwrite_an_existing_recording(self):
        with tempfile.TemporaryDirectory() as recording_dir:
            source = os.path.join(recording_dir, "capture.mkv")
            target_dir = os.path.join(recording_dir, "organized", "Game")
            existing = os.path.join(target_dir, "capture.mkv")
            os.makedirs(target_dir)
            with open(source, "wb") as recording:
                recording.write(b"new recording")
            with open(existing, "wb") as recording:
                recording.write(b"existing recording")

            mover = mover_module.RecordingMover()
            mover.destination_base = "organized"
            moved = mover.move_recording(source, "Game")

            self.assertEqual(moved, os.path.join(target_dir, "capture (1).mkv"))
            with open(existing, "rb") as recording:
                self.assertEqual(recording.read(), b"existing recording")
            with open(moved, "rb") as recording:
                self.assertEqual(recording.read(), b"new recording")

    def test_path_translation_matches_a_directory_not_its_prefix_siblings(self):
        mover = mover_module.RecordingMover()
        mover.path_translate = {"/records": "/mounted/records"}
        self.assertEqual(mover.translate_path("/records/clip.mkv"), "/mounted/records/clip.mkv")
        self.assertEqual(mover.translate_path("/records-old/clip.mkv"), "/records-old/clip.mkv")

    def test_failed_companion_lookup_falls_back_to_local_title(self):
        mover = mover_module.RecordingMover(
            local_title_provider=lambda: "Local Game"
        )
        mover.companion_url = "http://127.0.0.1:1"
        self.assertEqual(mover.get_window_title(), "Local Game")

    def test_app_name_checkbox_selects_the_second_local_command(self):
        mover = mover_module.RecordingMover()
        mover.update_settings(
            {
                "use_app_name": True,
                "app_name_command": "print-process-name",
                "track_command": "print-window-title",
            }
        )
        result = SimpleNamespace(returncode=0, stdout="game-binary\n")

        with mock.patch.object(mover_module.subprocess, "run", return_value=result) as run:
            self.assertEqual(mover.get_window_title(), "game-binary")

        self.assertEqual(run.call_args.args[0], "print-process-name")

    def test_app_name_uses_pywinctl_window_process_name(self):
        mover = mover_module.RecordingMover()
        mover.use_app_name = True
        active_window = SimpleNamespace(getAppName=lambda: "game-binary")

        with mock.patch.object(
            mover_module,
            "pywinctl",
            SimpleNamespace(getActiveWindow=lambda: active_window),
        ):
            self.assertEqual(mover.get_window_title(), "game-binary")


if __name__ == "__main__":
    unittest.main()
