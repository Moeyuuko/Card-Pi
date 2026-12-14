"""Exercise the interface without a display device, Pi account or real settings."""
import json
from pathlib import Path
from queue import Empty
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

from card_pi.app import App, DOWN, ENTER, ESC, KeyPress, Screen
from card_pi.device_screen import BACKSPACE, decode_key
from card_pi.pi import session_title, trash_session


class InterfaceTests(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        for mock in (patch("card_pi.pi.CONFIG", self.root / "config"),
                     patch("card_pi.pi.session_dirs", return_value=[self.root]),
                     patch.object(App, "check")):
            mock.start()
            self.addCleanup(mock.stop)
        self.app = App()
        self.app.cwd = self.root
        self.app.home()

    def session(self, name, cwd=None):
        path = self.root / (name + ".jsonl")
        path.write_text(json.dumps({"type": "session", "cwd": str(cwd or self.root)}) + "\n")
        return path

    def press(self, *keys):
        for key in keys:
            self.app.handle(KeyPress(key) if isinstance(key, int) else KeyPress(0, key))

    def test_hold_backspace(self):
        app = self.app
        press = decode_key(set(), BACKSPACE, 1, cardputer=True)
        self.assertTrue(decode_key(set(), BACKSPACE, 0, cardputer=True).released)
        self.assertFalse(app.can_repeat(press))
        for page in ("chat", "rename", "path", "binary", "dialog_input", "dialog_editor"):
            app.page = page
            app.draft = app.field = "甲乙abc"
            app.cursor = app.field_cursor = 4
            self.assertTrue(app.can_repeat(press))
            app.handle(press)
            app.handle(KeyPress(BACKSPACE, repeat=True))
            app.handle(KeyPress(BACKSPACE, repeat=True))
            self.assertEqual(app.draft if page == "chat" else app.field, "甲c")
        app.page = "chat"
        app.chinese = True
        app.ime = Mock()
        app.ime.view.return_value = ("pin", [], 0)
        app.ime.key.return_value = (True, "")
        app.handle(KeyPress(BACKSPACE, repeat=True))
        app.ime.key.assert_called_once_with(0xff08)
        self.assertEqual(app.draft, "甲乙abc")

    def test_home_keys_and_defaults(self):
        app = self.app
        self.press("7")
        self.assertEqual((app.page, app.selected), ("confirm_update", 0))
        self.press(ENTER)
        self.assertEqual(app.page, "home")
        app.settings.update(home_action="recent", home_keys=False)
        app.home()
        self.press("7")
        self.assertEqual((app.page, app.selected), ("home", 1))

    def test_resume_only_last_valid_session(self):
        app = self.app
        path = self.session("last")
        app.settings.update(last_project=str(self.root), session_files={str(self.root): str(path)})
        with patch.object(app, "start") as start:
            self.press("1")
            start.assert_called_once_with(path)
            trash_session(path)
            app.home()
            self.press("1")
            self.assertEqual(app.page, "sessions")
            self.session("last", self.root.parent)
            app.home()
            self.press("1")
            self.assertEqual(start.call_count, 1)

    def test_rename_cancel_and_delete_position(self):
        app = self.app
        for i in range(10):
            self.session(str(i))
        app.sessions()
        app.selected = 7
        title, path = app.rows[7]
        following = app.rows[8]
        with patch("card_pi.app.RPC") as rpc:
            self.press("7")
            self.assertEqual(app.field, title)
            self.press(ESC)
            rpc.assert_not_called()
        self.assertEqual((app.page, app.selected), ("sessions", 7))
        self.press("8")
        self.assertEqual(app.page, "sessions")
        self.assertFalse(path.exists())
        self.assertEqual(app.rows[app.selected], following)
        self.assertIn("(1)", app.rows[1][0])

    def test_forget_empty_project_and_restore(self):
        app = self.app
        project = str(self.root)
        first = self.session("first")
        self.session("second")
        app.settings.update(default_directory=project, last_project=project, session_files={project: str(first)})
        app.sessions()
        app.selected = 2
        self.press("8")
        app.handle(KeyPress(9, "8", repeat=True))
        self.assertIn(project, app.settings["recent"])
        self.assertEqual(len(app.rows), 3)
        self.press("8")
        self.assertEqual(app.page, "sessions")
        saved = App().settings
        self.assertNotIn(project, saved["recent"])
        self.assertNotIn("last_project", saved)
        self.assertEqual(saved["default_directory"], project)
        self.assertEqual(saved["session_files"][project], str(first))
        app.project(self.root)
        self.assertNotIn(project, app.settings["recent"])
        app.trash()
        self.press("8")
        self.assertEqual(app.page, "purge_session")
        self.press(ENTER)
        self.assertEqual(len(app.rows), 2)
        self.press(ENTER)
        self.assertEqual(App().settings["recent"], [project])

    def test_cleanup_previous_empty_projects(self):
        app = self.app
        empty = self.root / "empty"
        empty.mkdir()
        self.session("active")
        app.settings.update(recent=[str(empty), str(self.root)], last_project=str(empty))
        app.workspace()
        self.assertEqual(App().settings["recent"], [str(self.root)])
        self.assertEqual(app.rows[0][1], self.root)

    def test_purge_only_confirmed_project_entries(self):
        app = self.app
        for title in ("one", "two"):
            trash_session(self.session(title))
        trash_session(self.session("foreign", self.root.parent))
        app.trash()
        self.press("9", ENTER)
        self.assertEqual(len(app.rows), 2)
        self.press("9")
        trash_session(self.session("later"))
        self.press(DOWN, ENTER)
        self.assertEqual(len(app.rows), 1)
        self.assertIn("later", app.rows[0][0])
        self.assertEqual(len(list((self.root / ".card-pi-trash").glob("*.jsonl"))), 2)

    def test_session_cache_refresh(self):
        path = self.session("old")
        self.app.sessions()
        hits = session_title.cache_info().hits
        self.app.sessions()
        self.assertGreater(session_title.cache_info().hits, hits)
        with path.open("a") as stream:
            stream.write(json.dumps({"type": "session_info", "name": "new"}) + "\n")
        self.app.sessions()
        self.assertEqual(self.app.rows[2][0], "new")

    def test_preferences_survive_restart(self):
        app = self.app
        self.press("6", DOWN, DOWN, DOWN, ENTER)
        app.selected = next(i for i, row in enumerate(app.rows) if row[1] == "input_rows")
        self.press(ENTER)
        app.selected = 0
        self.press(ENTER, ESC)
        self.assertEqual((app.page, app.selected), ("settings", 3))
        self.assertEqual(App().display_value("input_rows"), 1)

    def test_feedback_and_timer(self):
        app = self.app
        app.page = "chat"
        app.rpc = Mock()
        app.rpc.events.get_nowait.side_effect = Empty
        app.draft = "test"
        with patch("card_pi.app.monotonic", return_value=10):
            app.flash("设置已保存")
            app.prompt()
            self.assertEqual(app.request_start, 10)
        with patch("card_pi.app.monotonic", return_value=12):
            app.update()
            self.assertFalse(app.toast)
            app.event({"type": "tool_execution_start", "toolCallId": "1", "toolName": "read"})
            self.assertEqual(app.running_tools["1"], ("read", 12))
            app.screen.render(app)
            app.event({"type": "tool_execution_end", "toolCallId": "1"})
            self.assertFalse(app.running_tools)
            self.assertEqual(app.request_start, 10)
            app.event({"type": "agent_end"})
            app.update()
            self.assertIsNone(app.request_start)

    def test_wrapped_input(self):
        screen = self.app.screen
        for text in ("", "abc\n", "会话" * 80, "会话" * 79, "one\n\ntwo\n", "a" * 300):
            for cursor in (0, len(text) // 2, len(text)):
                rows = screen.draft_lines(text, cursor, 3)
                self.assertLessEqual(len(rows), 3)
                self.assertEqual(sum(pos is not None for _, pos in rows), 1)
                self.assertTrue(all(screen.font.getlength(line) <= 280 for line, _ in rows))
                self.assertEqual(rows, Screen().draft_lines(text, cursor, 3))
