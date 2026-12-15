import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import windows
from fournisseurs import Settings
from service import Service


class ClientTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.preferences = self.root / "preferences.json"
        config = patch("fournisseurs.CONFIG", self.preferences)
        config.start()
        self.addCleanup(config.stop)

    def test_same_executable_different_product(self):
        path = self.root / "3DXChat_Data" / "app.info"
        path.parent.mkdir()
        path.write_text("Match3D\nMatch3D Reborn", encoding="utf-8")
        def title(hwnd, buf, size):
            buf.value = "Match3D Reborn" if hwnd == 1 else "3DXChat"
        with patch("windows.window_title", title), patch(
                "windows.process", return_value=(str(self.root / "3DXChat.exe"), 12)):
            self.assertTrue(windows.matches_game(1, "match3d"))
            self.assertFalse(windows.matches_game(1, "3dxchat"))
            self.assertFalse(windows.matches_game(2, "3dxchat"))
            path.write_text("SexGameDevil\n3DXChat", encoding="utf-8")
            self.assertTrue(windows.matches_game(2, "3dxchat"))
            self.assertFalse(windows.matches_game(1, "match3d"))

    def test_migration_persistence_and_separate_language_and_cache(self):
        self.preferences.write_text(json.dumps({"partner_languages": {"a": "it"}}))
        old = Settings.load()
        self.assertEqual(old.game, "3dxchat")
        new = old.update(dict(old.public(), game="match3d"))
        self.assertEqual(Settings.load(), new)
        self.assertEqual(new.partner_for("a"), "en")
        saved = new.with_partner("a", "de")
        self.assertEqual(saved.partner_for("a"), "de")
        self.assertEqual(saved.update(dict(saved.public(), game="3dxchat")).partner_for("a"), "it")
        self.assertNotEqual(old.channel_key("a"), new.channel_key("a"))
        with self.assertRaises(ValueError):
            new.update(dict(new.public(), game="unknown"))

    @patch("service.emit")
    @patch("service.win.game_window", return_value=2)
    def test_switch_cancels_stale_connections_and_ignores_old_window_commands(self, window, emit):
        service = Service()
        service.job = Mock()
        service.hwnd = 1
        old_source = service.source = Mock()
        old_cancel = service.connection_cancel
        service.open_keys.add("peer")
        service.closed_tabs.add("peer")
        service.live_tabs["peer"] = Mock()
        service.process(dict(service.settings.public(), action="settings", game="match3d"))
        self.assertTrue(old_cancel.is_set())
        old_source.close.assert_called_once()
        self.assertFalse(service.live_tabs or service.closed_tabs or service.open_keys)
        late = Mock()
        service.finish_job(("connected", late, old_cancel))
        late.close.assert_called_once()
        self.assertIsNone(service.source)
        self.assertTrue(service.connecting)
        self.assertEqual(service.hwnd, 2)
        window.assert_called_once_with("match3d", None)
        service.process(dict(action="send", game="3dxchat", window=1, key="peer"))
        self.assertEqual(emit.call_args.args[0], "failed")
        service.request_profile = Mock()
        service.process(dict(action="profile", game="match3d", window=1))
        service.request_profile.assert_not_called()

    @patch("service.emit")
    def test_no_switch_during_delivery(self, emit):
        service = Service()
        service.pending = Mock()
        service.process(dict(service.settings.public(), action="settings", game="match3d"))
        self.assertEqual(emit.call_args.args[0], "settings_error")
        self.assertFalse(self.preferences.exists())

    @patch("service.win.matches_game", return_value=False)
    def test_recheck_before_send(self, check):
        service = Service()
        service.hwnd = 1
        service.open_keys.add("peer")
        tab = service.tabs["peer"] = Mock(available=True)
        reply = Mock(hwnd=1, target_tab=tab, direction="en-fr")
        self.assertFalse(service.valid_target("peer", reply))
        check.assert_called_once_with(1, "3dxchat")
