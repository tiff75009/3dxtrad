import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from cache_traduction import TranslationCache
from fournisseurs import Settings
from memoire_jeu import Conversation, GameMemory, Message
from messages_jeu import outgoing, with_sprites
from mises_a_jour import MAX_BYTES, Updater, release_info
from reponse import Reply
from service import Service, Tab
from windows import ChatPointer, Rect


class Interactions(unittest.TestCase):
    def setUp(self):
        events = patch("service.emit")
        self.emit = events.start()
        self.addCleanup(events.stop)
        fake = patch("service.win")
        self.win = fake.start()
        self.addCleanup(fake.stop)
        self.win.foreground.return_value = 1
        self.win.key_state.return_value = 0
        self.win.mouse_held.return_value = False
        self.win.pointer.return_value = (800, 700)
        self.win.client.return_value = Rect(0, 0, 1024, 768)
        self.chat = Conversation((10, "peer", 52), "Peer", 21, Rect(30, 230, 320, 270), None, ())
        self.source = Mock()
        self.source.input_text.return_value = ""
        self.source.input_focused.return_value = False
        self.source.selected_quote.return_value = None
        self.source.conversation.return_value = self.chat
        self.source.conversations.return_value = self.chat, (self.chat,)
        self.source.profile_menu.return_value = None
        self.source.chat_tab_rect.return_value = Rect(75, 120, 200, 150)
        self.service = Service.__new__(Service)
        self.service.hwnd = 1
        self.service.source = self.source
        self.service.own_id = "self"
        self.service.settings = Settings()
        self.service.pending = self.service.profile = self.service.sending = self.service.translating_reply = None
        self.service.tabs = {"peer": Tab(self.chat)}
        self.service.live_tabs = {}
        self.service.open_keys = {"peer"}
        self.service.receipts = []
        self.service.dispatch = 0
        self.service.closed_tabs = set()
        self.service.emojis_sent = True
        self.service.live_blocked = ""
        self.service.live_running = False
        self.service.last_live_tab = None
        self.service.published_tabs = {}
        self.service.last_view = None
        self.service.cache = Mock()
        self.service.cache.load.return_value = {}
        self.service.cache.load_sent.return_value = {}
        self.reply = Reply(self.source, 1, self.chat, self.win)

    def start_send(self):
        self.service.prepare_send("peer", "Hello", self.reply, "Salut")
        self.service.commit("peer")
        self.tick()

    def tick(self):
        self.service.advance_send(self.service.sending.ready_at)

    def test_enter_on_empty_field_followed_by_full_send_without_pointer(self):
        self.start_send()
        self.win.enter.assert_called_once_with(1)
        self.tick()
        self.win.type_text.assert_not_called()
        self.source.input_focused.return_value = True
        self.tick()
        self.win.type_text.assert_called_once_with(1, "Hello")
        self.source.input_text.return_value = "He"
        self.tick()
        self.win.enter.assert_called_once()
        self.source.input_text.return_value = "Hello"
        self.tick()
        self.assertEqual(self.win.enter.call_count, 2)
        self.source.input_text.return_value = ""
        self.tick()
        self.assertEqual(self.service.receipts[0].source_text, "Salut")
        self.win.click.assert_not_called()
        self.win.set_cursor.assert_not_called()
        self.win.pointer.assert_not_called()

    def test_active_field_skips_focus_key_and_click(self):
        self.source.input_focused.return_value = True
        self.start_send()
        self.tick()
        self.win.type_text.assert_called_once_with(1, "Hello")
        self.win.enter.assert_not_called()
        self.win.click.assert_not_called()

    def test_no_enter_or_click_if_draft_appears(self):
        self.source.input_text.return_value = "Already typing"
        self.start_send()
        self.assertIsNone(self.service.sending)
        self.win.enter.assert_not_called()
        self.win.click.assert_not_called()
        self.win.type_text.assert_not_called()

    def test_wait_for_physical_enter_release_before_any_input(self):
        self.win.key_state.return_value = -32768
        self.start_send()
        self.win.enter.assert_not_called()
        self.win.type_text.assert_not_called()
        self.win.key_state.return_value = 0
        self.tick()
        self.win.enter.assert_called_once()

    def test_one_click_fallback_only_and_restore_at_focus(self):
        self.start_send()
        self.service.advance_send(self.service.sending.focus_deadline)
        self.win.click.assert_called_once_with(1, (48, 242))
        self.win.pointer.return_value = (48, 242)
        self.source.input_focused.return_value = True
        self.tick()
        self.win.set_cursor.assert_called_once_with(800, 700)
        self.win.type_text.assert_called_once_with(1, "Hello")

    def test_moving_the_mouse_cancels_further_clicks_and_restore(self):
        pointer = ChatPointer(1, self.win)
        pointer.move((80, 90), click=True)
        self.win.pointer.return_value = (70, 88)
        with self.assertRaises(RuntimeError):
            pointer.move((30, 10), click=True)
        pointer.restore()
        self.win.click.assert_called_once()
        self.win.set_cursor.assert_not_called()

    def test_different_chat_before_typing_cancels_send(self):
        self.start_send()
        self.source.conversation.return_value = Conversation((10, "other", 52), "Other", 21, self.chat.input_rect, None, ())
        self.tick()
        self.assertIsNone(self.service.sending)
        self.win.type_text.assert_not_called()

    def test_game_echo_prevents_second_enter_when_text_is_still_visible(self):
        self.source.input_focused.return_value = True
        self.start_send()
        self.tick()
        self.source.input_text.return_value = "Hello"
        self.tick()
        echo = Message(("server",), "Me", "Hello", "12:02", None, "self")
        self.source.conversation.return_value = Conversation(
            self.chat.key, "Peer", 21, self.chat.input_rect, None, (echo,))
        self.service.advance_send(self.service.sending.receipt.deadline)
        self.win.enter.assert_called_once()
        self.assertEqual(len(self.service.receipts), 1)

    def test_translation_result_discarded_if_conversation_replaced(self):
        self.service.job = Mock()
        self.service.translate_reply = Mock(return_value="Hello")
        self.service.process({"action": "send", "key": "peer", "text": "Salut"})
        self.service.tabs["peer"] = Tab(self.chat)
        job = self.service.job.call_args.args[0]
        self.service.finish_job(job())
        self.assertIsNone(self.service.pending)
        self.assertEqual(self.emit.call_args.args[0], "failed")

    def test_profile_waits_for_game_then_checks_player(self):
        self.win.foreground.return_value = 2
        self.service.process({"action": "profile", "key": "peer", "panel": 2})
        now = self.service.profile.deadline - 1.5
        self.service.advance_profile(now)
        self.win.click.assert_not_called()
        self.emit.assert_not_called()
        self.win.foreground.return_value = 1
        self.service.advance_profile(now + .1)
        self.win.click.assert_called_once_with(1, (97, 135), right=True)
        self.win.pointer.return_value = (97, 135)
        self.source.profile_menu.return_value = "PEER", Rect(100, 100, 180, 160)
        self.service.advance_profile(now + .2)
        self.win.click.assert_called_with(1, (140, 130))
        self.assertEqual(self.win.click.call_count, 2)

    def test_foreign_window_stops_profile_without_click(self):
        self.win.foreground.return_value = 3
        self.service.process({"action": "profile", "key": "peer", "panel": 2})
        self.service.advance_profile(self.service.profile.deadline - 1.5)
        self.win.click.assert_not_called()
        self.assertIsNone(self.service.profile)

    def test_empty_inactive_private_tabs_are_found_on_all_sides(self):
        reader = GameMemory.__new__(GameMemory)
        reader.pid = 10
        reader.manager = Mock(return_value=1)
        reader.conversation = Mock(return_value=None)
        reader.pointer = Mock(return_value=0)
        reader.number = Mock(return_value=-1)
        reader.kind = Mock(return_value="")
        reader.transform_of = Mock(return_value=0)
        reader.named_child = Mock(return_value=1)
        reader.children = Mock(side_effect=lambda node: {1: (2,), 2: (3,), 3: (4,)}.get(node, ()))
        reader.node_is_active = Mock(side_effect=lambda n: bool(n))
        reader.component = Mock(side_effect=lambda n, t: 10 if n == 4 and t == "PMPanel" else 0)
        reader.private_recipient = Mock(return_value=("peer", "Peer", 52))
        for side in ("Left", "Top", "Bottom", "Right"):
            reader.node_name = Mock(return_value=(side + "PMLayout").encode())
            active, views = reader.conversations(None)
            self.assertIsNone(active)
            self.assertEqual([view.key for view in views], [self.chat.key])

    def test_unavailable_local_drops_stale_history_and_refuses_send(self):
        msg = Message(("previous",), "Peer", "Hello", "12:00", None, "peer")
        local = Conversation((10, "room-local", 10), "Local", 0, None, None, (msg,))
        self.source.conversations.return_value = None, (local,)
        self.source.local_available.return_value = True
        self.service.read_chat()
        self.assertEqual(self.service.tabs["room-local"].history, [msg])
        self.source.local_available.return_value = False
        self.service.process({"action": "send", "key": "room-local", "text": "Salut"})
        self.assertFalse(self.service.tabs["room-local"].history)
        self.assertIsNone(self.service.pending)
        self.assertEqual(self.emit.call_args.args[0], "failed")

    def test_same_text_from_self_does_not_inherit_a_peers_translation(self):
        msg = Message(("id",), "Me", "Hi", "12:00", None, "self")
        self.service.snapshot = self.chat
        self.service.tabs["peer"].history = [msg]
        self.service.tabs["peer"].translated = {msg.key: "Salut"}
        self.service.publish()
        row = self.emit.call_args.kwargs["tabs"][0]["messages"][0]
        self.assertIsNone(row["translation"])

    def test_idle_live_does_not_rescan_history_and_next_message_is_translated(self):
        class History(list):
            scans = 0

            def __reversed__(self):
                self.scans += 1
                return super().__reversed__()

        self.service.snapshot = self.chat
        self.service.live_worker = Mock()
        tab = self.service.tabs["peer"]
        tab.history = History(Message((str(i),), "Peer", "Hello", "12:02", None, "peer") for i in range(5000))
        self.service.process({"action": "live", "key": "peer", "enabled": True})
        for _ in range(20):
            self.service.update_live()
        self.assertEqual(tab.history.scans, 1)
        self.service.live_worker.submit.assert_not_called()
        new = Message(("new",), "Peer", "Hi", "12:03", None, "peer")
        tab.history.append(new)
        tab.revision += 1
        self.service.update_live()
        self.assertEqual(tab.in_flight, {new.key})
        self.service.live_worker.submit.assert_called_once()

    def test_local_first_action_is_not_a_room_change_when_confirmed(self):
        provisional = Message((11, 12), "Me", "waves", "12:00", None, "self", "emote")
        stable = Message(("server",), "Me", "waves", "12:00", None, "self", "emote")
        self.source.local_available.return_value = True
        for msg in (provisional, stable):
            local = Conversation((10, "room-local", 10), "Local", 0, None, None, (msg,))
            self.source.conversations.return_value = None, (local,)
            self.service.read_chat()
            if msg.provisional:
                self.service.tabs["room-local"].sent_source[msg.key] = "salue"
        self.assertEqual(self.service.tabs["room-local"].sent_source, {stable.key: "salue"})

    def test_only_text_fragments_need_translation(self):
        translate = Mock(side_effect=AssertionError("unexpected translation"))
        for text in ["?", "123", "😊", '?! <sprite name="smile">', "https://example.com/a"]:
            self.assertEqual(outgoing(text, translate), text)
            self.assertEqual(with_sprites(text, translate), text)
        self.assertEqual(outgoing("/me 😊", translate), "/me 😊")
        with self.assertRaises(ValueError):
            outgoing('test <sprite name="smile">', lambda _: "")

    def test_multiple_cache_batches_and_repeated_message(self):
        with tempfile.TemporaryDirectory() as folder:
            cache = TranslationCache(Path(folder) / "test.sqlite3")
            rows = [Message((i,), "Peer", str(i), "12:00", None, "peer") for i in range(805)]
            cache.save("peer", [(rows[i], "word") for i in (0, 400, 804)])
            rows.append(Message((805,), "Peer", "400", "12:01", None, "peer"))
            self.assertEqual(cache.load("peer", rows), {(i,): "word" for i in (0, 400, 804, 805)})


class UpdateTests(unittest.TestCase):
    def test_multilingual_release_size_is_accepted(self):
        release = release_info("v0.2.21", 867286300, "sha256:" + "a" * 64)
        with patch("mises_a_jour.latest_release", return_value=release), patch(
                "mises_a_jour.can_install", return_value=True):
            updater = Updater()
            self.assertTrue(updater.check("0.2.20")["can_install"])
            self.assertEqual(updater.check("0.2.21")["status"], "current")

    def test_invalid_installer_sizes_and_digest_stay_blocked(self):
        for size in (0, True, -1, MAX_BYTES + 1):
            with self.assertRaises(ValueError):
                release_info("v0.2.21", size, "sha256:" + "b" * 64)
        self.assertFalse(release_info("v0.2.21", 867286300, "bad").digest)
