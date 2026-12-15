import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from cache_traduction import TranslationCache
from fournisseurs import OpenAIError, Settings, translate_openai
from memoire_jeu import Conversation, Message, QuotedMessage
from messages_jeu import display_text, outgoing, with_sprites
from reponse import Reply
from service import SendReceipt, Service, Tab, merge_history
from windows import Rect


def message(identifier, text="Hello", sender="self", kind="chat"):
    return Message(identifier, "", text, "12:00", None, sender, kind)


def conversation(key="recipient", messages=()):
    return Conversation((1, key, 100), "Peer", 0, None, None, messages)


class ChatTests(unittest.TestCase):
    def setUp(self):
        # The synthetic window handle in this fixture is not a real Windows client.
        client = patch("service.win.matches_game", return_value=True)
        client.start()
        self.addCleanup(client.stop)
        self.service = Service.__new__(Service)
        self.service.hwnd = 1
        self.service.own_id = "self"
        self.service.snapshot = conversation()
        self.tab = Tab(self.service.snapshot)
        self.service.tabs = {"recipient": self.tab}
        self.service.open_keys = {"recipient"}
        self.service.live_tabs = {}
        self.service.live_blocked = ""
        self.service.last_view = None
        self.service.published_tabs = {}
        self.service.receipts = []
        self.service.dispatch = 0
        self.service.sending = None
        self.service.profile = None
        self.service.pending = None
        self.service.translating_reply = None
        self.service.source = Mock()
        self.service.settings = Settings()
        self.service.read_chat = Mock()
        self.service.job = Mock(side_effect=AssertionError("unexpected translation"))

    def test_chat_languages_set_both_directions(self):
        settings = Settings(language="it", partner_language="en", partner_languages={"recipient": "de"})
        self.service.settings = settings
        self.assertEqual(self.service.incoming_direction("recipient"), "de-it")
        self.assertEqual(self.service.incoming_direction("room-local"), "en-it")
        translated = Mock(return_value="Guten Abend")
        self.service.engine = Mock()
        self.service.translate = translated
        self.service.translate_reply("Buonasera", Settings(language="it", partner_language="de"))
        args, kwargs = translated.call_args
        self.assertEqual(args[:2], ("Buonasera", "it-de"))
        self.assertEqual(kwargs, {"outgoing": True})
        self.assertEqual(self.service.translate_reply("Ciao", Settings(language="it", partner_language="it")), "Ciao")
        translated.assert_called_once()

    def test_colors_are_scoped_and_malformed_text_is_not_lost(self):
        body = 'A<CoLoR="#33f098">Б<#f00>猫</color>🙂</color>!<color=blue>test</COLOR>'
        self.assertEqual(display_text(body), [
            (None, "A"), ("#33f098", "Б"), ("#f00", "猫"), ("#33f098", "🙂"),
            (None, "!"), ("#0000ff", "test"),
        ])
        self.assertEqual(display_text("<color=#11223380>alpha"), [("#11223380", "alpha")])
        for plain in ("3 < 5 > 1", "<3", "</color>", "<color=#12345>Hi</color>",
                      "<color=#zzzzzz>Hi</color>", '<sprite name="heart">', None):
            self.assertEqual(display_text(plain), plain)

    @patch("service.emit")
    def test_colored_roll_order_translates_the_caption_and_updates_the_quote(self, emit):
        names = "luna, one, star, blue, sky, seven"
        body = f"Roll order: <color=#33f098>{names}</color>"
        msg = Message(("emote",), "Ari", body, "11:03", None, "recipient", "emote")
        quote = QuotedMessage(msg.key, msg.author, body, msg.time)
        reply = Message(("reply",), "Moi", "OK", "11:03", None, "self", quote=quote)
        self.tab.history = [msg, reply]
        self.service.update_live = Mock()
        self.service.cache = Mock()
        self.service.live_engine = Mock()
        self.service.live_engine.translate.return_value = "Ordre de lancer :"
        self.service.publish()
        raw = emit.call_args.kwargs["tabs"][0]["messages"][0]["text"]
        self.assertEqual(raw, [(None, "Roll order: "), ("#33f098", names)])
        self.service.finish_job(self.service.translate_live("recipient", self.tab, self.tab.token,
                                                           [msg], self.service.settings, "en-fr"))
        self.service.live_engine.translate.assert_called_once_with("Roll order:", "en-fr")
        rows = emit.call_args.kwargs["tabs"][0]["messages"]
        self.assertEqual(rows[0]["translation"], [(None, "Ordre de lancer : "), ("#33f098", names)])
        self.assertEqual(rows[1]["quote"]["text"], rows[0]["translation"])
        self.assertEqual(rows[0]["kind"], "emote")
        self.assertEqual(msg.text, body)

    def test_repeated_custom_sprite_never_goes_to_the_translator(self):
        icon = '<sprite name="bra2">'
        source = f"{icon} Steal n gain one item back {icon}"
        translate = Mock(return_value="Vole et récupère un objet")
        for batch in (True, False):
            translate.reset_mock()
            self.assertEqual(with_sprites(source, translate, batch=batch),
                             f"{icon} Vole et récupère un objet {icon}")
            translate.assert_called_once_with("Steal n gain one item back")
            self.assertEqual(outgoing(icon + icon, translate, batch=batch), icon + icon)
            self.assertEqual(translate.call_count, 1)

    def test_color_boundaries_preserve_punctuation_commands_and_sprites(self):
        original = '/me <color=red>hey</color>!<sprite name="heart"> <#abc>yes</color>.'
        translated = '/me <color=red>salut</color>!<sprite name="heart"> <#abc>oui</color>.'
        self.assertEqual(outgoing(original, {"hey": "salut", "yes": "oui"}.__getitem__), translated)
        for text in ("<color=red>/roll</color>", "<color=red> </color>"):
            with self.assertRaises(ValueError):
                outgoing(text, lambda phrase: phrase)
        self.assertEqual(with_sprites("<color=#abc>1, 2, 3</color>", None), "<color=#abc>1, 2, 3</color>")

    @patch("fournisseurs.urllib.request.urlopen")
    def test_multicolor_openai_message_uses_one_request_without_tags(self, send):
        settings = Settings(provider="openai")
        self.service.live_engine = None
        self.service.engine = None
        response = send.return_value.__enter__.return_value
        response.read.return_value = json.dumps({
            "status": "completed", "output": [{"type": "message",
                "content": [{"type": "output_text", "text": '["Hello", "world"]'}]}],
        }).encode()
        body = 'Salut <color=#aabbcc>monde</color>!'
        expected = 'Hello <color=#aabbcc>world</color>!'
        with patch.object(Settings, "key", return_value="test-key"):
            msg = message(("one",), body, "recipient")
            outcomes = self.service.translate_live("recipient", self.tab, 1, [msg], settings, "fr-en")[-1]
            self.assertEqual(outcomes, [(msg, expected, None)])
            send.assert_called_once()
            payload = json.loads(send.call_args.args[0].data)
            self.assertEqual(json.loads(payload["input"][1]["content"]), ["Salut", "monde"])
            send.reset_mock()
            self.assertEqual(outgoing("/me " + body, lambda p: self.service.translate_reply(p, settings),
                                      batch=True), "/me " + expected)
            send.assert_called_once()
            for bad in ('["Hi"]', '["Hi", "<color=red>hello"]', "not json"):
                response.read.return_value = json.dumps({
                    "status": "completed", "output": [{"type": "message",
                        "content": [{"type": "output_text", "text": bad}]}],
                }).encode()
                with self.assertRaises(OpenAIError):
                    self.service.translate_reply(["Salut", "monde"], settings)

    def test_reopening_preserves_colored_cache_and_ignores_damaged_old_tags(self):
        msg = message(("original",), "<color=#33f098>Hello</color>")
        plain = message(("plain",), "Hi")
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "translations.sqlite3"
            cache = TranslationCache(path)
            cache.save("peer", [(msg, "<couleur=#33f098>Salut</couleur>"), (plain, "Salut")])
            self.assertEqual(TranslationCache(path).load("peer", [msg, plain]), {plain.key: "Salut"})
            fixed = "<color=#33f098>Salut</color>"
            cache.save("peer", [(msg, fixed)])
            self.assertEqual(TranslationCache(path).load("peer", [msg, plain]),
                             {msg.key: fixed, plain.key: "Salut"})

    def test_language_change_loads_only_the_new_pair_and_invalidates_active_work(self):
        self.tab.history = [message(("one",), "Hello", sender="recipient")]
        self.tab.translated = {("one",): "Bonjour"}
        self.tab.in_flight = {("one",)}
        self.service.cache = Mock()
        self.service.cache.load.return_value = {("one",): "Hallo"}
        self.service.settings = Settings(language="de")
        self.service.reset_language_pair("recipient", self.tab)
        self.service.cache.load.assert_called_once_with(("recipient", "en-de"), self.tab.history)
        self.assertEqual(self.tab.translated, {("one",): "Hallo"})
        self.assertEqual(self.tab.token, 1)
        self.assertFalse(self.tab.in_flight)

    def test_openai_uses_selected_languages_for_both_directions(self):
        settings = Mock(model="test-model", reply_tone="natural")
        settings.key.return_value = "test-key"
        response = Mock()
        response.read.return_value = json.dumps({
            "status": "completed", "output": [{"type": "message",
                "content": [{"type": "output_text", "text": "test"}]}],
        }).encode()
        with patch("fournisseurs.urllib.request.urlopen") as send:
            send.return_value.__enter__.return_value = response
            translate_openai(settings, "Ciao", "it-de", outgoing=True)
            self.assertIn("from Italian into German", json.loads(send.call_args.args[0].data)["input"][0]["content"])
            translate_openai(settings, "Hallo", "de-it")
            self.assertIn("from German into natural, informal Italian",
                          json.loads(send.call_args.args[0].data)["input"][0]["content"])

    @patch("service.emit")
    def test_only_changed_messages_are_sent(self, emit):
        self.tab.history = [message((str(row),), sender="recipient") for row in range(5000)]
        self.service.publish()
        initial = emit.call_args.kwargs
        self.assertEqual(len(initial["tabs"][0]["messages"]), 5000)
        self.tab.history.append(message(("new",), "Newest message"))
        self.tab.revision += 1
        self.service.publish()
        delta = emit.call_args.kwargs
        self.assertEqual(len(delta["tabs"][0]["messages"]), 1)
        self.assertNotIn("order", delta["tabs"][0])
        self.assertLess(len(json.dumps(delta)), len(json.dumps(initial)) // 100)
        self.tab.translated[("42",)] = "Bonjour"
        self.tab.revision += 1
        self.service.publish()
        rows = emit.call_args.kwargs["tabs"][0]["messages"]
        self.assertEqual([(row["id"], row["translation"]) for row in rows], [("42", "Bonjour")])
        emit.reset_mock()
        self.service.publish()
        emit.assert_not_called()
        self.tab.history.pop(0)
        self.tab.revision += 1
        self.service.publish()
        update = emit.call_args.kwargs["tabs"][0]
        self.assertEqual(update["removed"], ["0"])
        self.assertEqual(update["order"][0], "1")

    @patch("service.emit")
    @patch("service.Reply")
    def test_send_translates_once_before_handing_off_to_the_game(self, reply, emit):
        reply.return_value.hwnd = 1
        reply.return_value.key = self.tab.conversation.key
        self.service.translate_reply = Mock(return_value="See you")
        self.service.job = Mock(side_effect=lambda job: self.service.finish_job(job()))
        self.service.process({"action": "send", "key": "recipient", "text": "À plus"})
        self.service.translate_reply.assert_called_once_with("À plus", self.service.settings)
        emit.assert_called_once_with("commit", key="recipient", hwnd=1)
        self.assertEqual(self.service.pending[:3], ("recipient", "See you", reply.return_value))
        self.assertEqual(self.service.pending[4], "À plus")

    @patch("service.emit")
    def test_single_translation_in_normal_mode_updates_only_its_bubble(self, emit):
        first = message(("first",), "Hello", sender="recipient")
        second = message(("second",), "How are you?", sender="recipient")
        self.tab.history = [first, second]
        self.service.update_live = Mock()
        self.service.cache = Mock()
        self.service.publish()
        self.service.process({"action": "translate_messages", "key": "recipient", "ids": ["first"]})
        self.assertEqual(self.tab.requested, {first.key})
        self.service.finish_job(("live", "recipient", self.tab, self.tab.token, [(first, "Salut", None)]))
        rows = emit.call_args.kwargs["tabs"][0]["messages"]
        self.assertEqual([(row["id"], row["translation"]) for row in rows], [("first", "Salut")])
        self.assertFalse(self.tab.requested)

    @patch("service.emit")
    @patch("service.Reply")
    def test_roll_is_sent_without_translation(self, reply, emit):
        reply.return_value.hwnd = 1
        self.service.process({"action": "send", "key": "recipient", "text": "/roll100"})
        self.service.job.assert_not_called()
        emit.assert_called_once_with("commit", key="recipient", hwnd=1)
        self.assertEqual(self.service.pending[1], "/roll100")

    @patch("service.emit")
    def test_send_waits_for_a_new_confirmed_row_in_the_right_chat(self, emit):
        release = message(("new",), "Want to join me?")
        receipt = SendReceipt("recipient", 1, release.text, {("old",)}, 20, None)
        self.service.receipts = [receipt]
        invalid = (
            message(("old",), release.text),
            message((123, 123), release.text),
            message(("incoming",), release.text, sender="recipient"),
            message(("different",), "Different text"),
        )
        self.service.confirm_reply({"recipient": conversation(messages=invalid),
                                    "other": conversation("other", (release,))}, 19)
        self.assertEqual(self.service.receipts, [receipt])
        emit.assert_not_called()
        self.service.confirm_reply({"recipient": conversation(messages=(release,))}, 19.5)
        emit.assert_called_once_with("sent", key="recipient", dispatch=0)
        self.assertEqual(self.service.receipts, [])

    @patch("service.emit")
    def test_expired_send_is_uncertain(self, emit):
        self.service.receipts = [SendReceipt("recipient", 1, "Hello", set(), 20, None)]
        self.service.confirm_reply({}, 20)
        emit.assert_called_once_with("send_uncertain", key="recipient", dispatch=0)

    @patch("service.emit")
    def test_sent_original_uses_the_confirmed_row_and_reappears_from_cache(self, emit):
        first = message(("first",), "Good night")
        second = message(("second",), "Good night")
        received = message(("third",), "Good night", sender="recipient")
        self.tab.history = [first, second, received]
        self.service.receipts = [
            SendReceipt("recipient", 1, "Good night", set(), 20, None, 1, source_text="Bonne nuit"),
            SendReceipt("recipient", 1, "Good night", set(), 20, None, 2, source_text="  Dors bien !"),
        ]
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "translations.sqlite3"
            self.service.cache = TranslationCache(path)
            self.service.confirm_reply({"recipient": conversation(messages=tuple(self.tab.history))}, 19)
            self.service.publish()
            rows = emit.call_args.kwargs["tabs"][0]["messages"]
            self.assertEqual([(row["text"], row["translation"], row["incoming"]) for row in rows], [
                ("Good night", "Bonne nuit", False),
                ("Good night", "  Dors bien !", False),
                ("Good night", None, True),
            ])
            reopened = TranslationCache(path)
            self.assertEqual(reopened.load_sent("recipient", self.tab.history), {
                first.key: "Bonne nuit", second.key: "  Dors bien !",
            })
            self.assertEqual(reopened.load_sent("other", self.tab.history), {})
            self.assertEqual(reopened.load("recipient", self.tab.history), {})
            reopened.save("recipient", [(received, "Bonne nuit")])
            reopened.save(("recipient", "en-it"), [(received, "Buonanotte")])
            self.assertEqual(reopened.load("recipient", [received]), {received.key: "Bonne nuit"})
            self.assertEqual(reopened.load(("recipient", "en-it"), [received]), {received.key: "Buonanotte"})

    def test_game_commands_can_confirm_from_own_local_echo(self):
        chat = conversation()
        action = SendReceipt("recipient", 1, "/me waves", set(), 20, None)
        roll = SendReceipt("recipient", 1, "/roll100", set(), 20, None)
        self.assertTrue(action.matches(message((10, 20), "waves", kind="emote"), chat, "self"))
        self.assertTrue(roll.matches(message((10, 21), "rolls out 19 of 100", kind="roll"), chat, "self"))
        self.assertFalse(roll.matches(message((10, 22), "rolls out 19 of 100", "recipient", "roll"),
                                      chat, "self"))

    @patch("service.win")
    def test_profile_uses_private_tab_then_verified_native_button(self, win):
        frame = Rect(0, 0, 250, 250)
        game_tab = Rect(100, 50, 180, 75)
        button = Rect(80, 80, 110, 110)
        win.foreground.return_value = 1
        win.mouse_held.return_value = False
        win.pointer.side_effect = [(20, 20), (122, 62), button.center]
        win.client.return_value = frame
        self.service.source.conversations.return_value = None, (self.tab.conversation,)
        self.service.source.chat_tab_rect.return_value = game_tab
        self.service.source.profile_menu.side_effect = [None, ("Peer", button)]
        self.service.process({"action": "profile", "key": "recipient"})
        now = self.service.profile.deadline - 1
        self.service.advance_profile(now)
        win.click.assert_called_once_with(1, (122, 62), right=True)
        self.service.advance_profile(now + 0.1)
        win.click.assert_called_with(1, button.center)
        self.service.advance_profile(now + 0.21)
        self.assertIsNone(self.service.profile)
        win.set_cursor.assert_called_once_with(20, 20)

    @patch("service.emit")
    @patch("service.win")
    def test_local_profile_only_clicks_menu_for_the_intended_author(self, win, emit):
        frame = Rect(0, 0, 250, 250)
        local = conversation("room-local")
        author = Message(("local-id",), "Other", "Hi", "12:02", None, "player-id")
        self.service.tabs = {"room-local": Tab(local, history=[author])}
        self.service.open_keys = {"room-local"}
        self.service.source.conversations.return_value = local, (local,)
        self.service.source.conversation.return_value = local
        self.service.source.profile_message_point.return_value = (52, 94)
        self.service.source.profile_menu.side_effect = [None, ("Someone Else", frame)]
        win.mouse_held.return_value = False
        win.foreground.return_value = 1
        win.client.return_value = frame
        self.service.process({"action": "profile", "key": "room-local", "id": "local-id"})
        now = self.service.profile.deadline - 1
        self.service.advance_profile(now)
        self.service.source.profile_message_point.assert_called_once_with(local, author, frame)
        self.service.advance_profile(now + 0.1)
        win.click.assert_called_once_with(1, (52, 94), right=True)
        emit.assert_called_once_with("notice", text="Le menu du jeu affiche un autre joueur. Ferme-le et réessaie.")
        self.assertIsNone(self.service.profile)

    @patch("service.emit")
    @patch("service.win.key_state", return_value=0)
    def test_enter_starts_confirmation_after_the_game_consumes_the_text(self, _key_state, emit):
        reply = Mock(hwnd=1, key=self.tab.conversation.key, quote_key=None)
        reply.check.return_value = conversation(messages=(message(("existing",)),))
        self.service.prepare_send("recipient", "Hello", reply)
        self.service.commit("recipient")
        for _ in range(4):
            self.service.advance_send(self.service.sending.ready_at)
        reply.submit.assert_called_once_with("Hello")
        emit.assert_called_once_with("commit", key="recipient", hwnd=1)
        self.assertEqual(self.service.receipts, [])
        self.service.advance_send(self.service.sending.ready_at)
        self.assertIn(("existing",), self.service.receipts[0].known)
        self.assertIsNone(self.service.sending)
        emit.assert_called_with("awaiting_send", key="recipient", dispatch=1)

    @patch("service.emit")
    @patch("service.win.key_state", return_value=0)
    def test_enter_retries_once_only_while_the_game_field_still_contains_the_text(self, _keys, emit):
        reply = Mock(hwnd=1, key=self.tab.conversation.key, quote_key=None)
        reply.check.return_value = conversation()
        reply.consumed.return_value = False
        self.service.prepare_send("recipient", "Hello", reply)
        self.service.commit("recipient")
        for _ in range(4):
            self.service.advance_send(self.service.sending.ready_at)
        self.service.advance_send(self.service.sending.receipt.deadline)
        self.assertEqual(reply.submit.call_count, 2)
        self.service.advance_send(self.service.sending.receipt.deadline)
        self.assertEqual(reply.submit.call_count, 2)
        # Enter was already submitted. Tracking its echo prevents duplicate
        # messages when the game is slow to clear the field.
        self.assertEqual(len(self.service.receipts), 1)
        self.assertEqual(emit.call_args.args[0], "awaiting_send")

    @patch("service.emit")
    @patch("service.Reply")
    def test_pending_confirmation_does_not_block_the_next_send(self, reply, emit):
        reply.return_value.hwnd = 1
        reply.return_value.key = self.tab.conversation.key
        self.service.receipts = [SendReceipt("recipient", 1, "Hello", set(), 20, None, 1)]
        self.service.translate_reply = Mock(return_value="Hi")
        self.service.job = Mock(side_effect=lambda job: self.service.finish_job(job()))
        self.service.process({"action": "send", "key": "recipient", "text": "Salut"})
        emit.assert_called_once_with("commit", key="recipient", hwnd=1)
        self.assertEqual(self.service.pending[1], "Hi")

    @patch("service.emit")
    def test_one_echo_cannot_confirm_two_identical_sends(self, emit):
        first = SendReceipt("recipient", 1, "Hello", set(), 20, None, 1)
        second = SendReceipt("recipient", 1, "Hello", set(), 21, None, 2)
        self.service.receipts = [first, second]
        chats = {"recipient": conversation(messages=(message(("new",)),))}
        self.service.confirm_reply(chats, 19)
        self.service.confirm_reply(chats, 19.5)
        self.assertEqual(self.service.receipts, [second])
        emit.assert_called_once_with("sent", key="recipient", dispatch=1)

    @patch("service.emit")
    def test_existing_translation_updates_the_quote_in_the_message_delta(self, emit):
        source = Message(("original",), "Other", "Hi", "12:02", None, "recipient")
        quote = QuotedMessage(source.key, source.author, source.text, source.time)
        response = Message(("reply",), "Me", "Hello", "12:03", None, "self", quote=quote)
        self.tab.history = [source, response]
        self.service.publish()
        rows = emit.call_args.kwargs["tabs"][0]["messages"]
        self.assertEqual(rows[1]["quote"], {"author": "Other", "time": "12:02", "text": "Hi"})
        self.tab.translated[source.key] = "Salut"
        self.tab.revision += 1
        self.service.publish()
        rows = emit.call_args.kwargs["tabs"][0]["messages"]
        self.assertEqual(rows[1]["quote"]["text"], "Salut")
        response_without_reference = Message(("reply",), "Me", "Hello", "12:03", None, "self")
        self.assertIs(merge_history(self.tab.history, (response_without_reference,)), self.tab.history)

    def test_reply_selects_and_checks_the_native_quote_before_submit(self):
        frame = Rect(0, 0, 250, 250)
        chat = Conversation((1, "recipient", 100), "Peer", 20, frame, frame, ())
        transport = Mock()
        transport.mouse_held.return_value = False
        transport.pointer.side_effect = [(10, 10), (30, 70)]
        transport.foreground.return_value = 1
        transport.client.return_value = frame
        source = Mock()
        source.conversation.return_value = chat
        source.input_text.return_value = ""
        source.selected_quote.return_value = None
        source.quote_target.return_value = 57, (30, 70)
        source.quote_button.return_value = (170, 69)
        reply = Reply(source, 1, chat, transport)
        reply.quote_key = ("original",)
        self.assertFalse(reply.select_quote())
        transport.move_pointer.assert_called_once_with(1, (30, 70))
        self.assertFalse(reply.select_quote())
        transport.click.assert_called_once_with(1, (170, 69))
        source.selected_quote.return_value = ("other",)
        with self.assertRaises(RuntimeError):
            reply.submit("Hi")
        transport.enter.assert_not_called()
        source.selected_quote.return_value = reply.quote_key
        self.assertTrue(reply.select_quote())
        source.input_text.return_value = "Hi"
        reply.submit("Hi")
        transport.enter.assert_called_once_with(1)

    def test_quoted_send_confirmation_requires_the_matching_quote(self):
        chat = conversation()
        receipt = SendReceipt("recipient", 1, "Hi", set(), 20, None, quote_key=("original",))
        self.assertFalse(receipt.matches(message(("new",), "Hi"), chat, "self"))
        echo = Message(("new",), "Me", "Hi", "12:03", None, "self",
                       quote=QuotedMessage(("original",), "Other", "Hello", "12:02"))
        self.assertTrue(receipt.matches(echo, chat, "self"))

    @patch("service.emit")
    @patch("service.Reply")
    def test_send_passes_the_original_message_id_to_the_native_composer(self, reply, emit):
        reply.return_value.key = self.tab.conversation.key
        source = Message(("original",), "Other", "Hi", "12:02", None, "recipient")
        self.tab.history = [source]
        reply.return_value.hwnd = 1
        self.service.translate_reply = Mock(return_value="See you")
        self.service.job = Mock(side_effect=lambda job: self.service.finish_job(job()))
        command = {"action": "send", "key": "recipient", "text": "À plus"}
        self.service.process(dict(command, quote_id="unknown"))
        self.service.job.assert_not_called()
        emit.assert_called_once_with("failed", text="Cette citation n’est pas disponible pour ce message.")
        emit.reset_mock()
        self.service.process(dict(command, quote_id="original"))
        self.assertEqual(reply.return_value.quote_key, ("original",))
        emit.assert_called_once_with("commit", key="recipient", hwnd=1)
        path = reply.return_value
        path.select.return_value = False
        path.select_quote.side_effect = [False, True]
        self.service.commit("recipient")
        self.service.advance_send(self.service.sending.ready_at)
        path.focus.assert_not_called()
        path.fill.assert_not_called()
        self.service.advance_send(self.service.sending.ready_at)
        path.focus.assert_called_once()
        self.service.advance_send(self.service.sending.ready_at)
        path.fill.assert_called_once_with("See you")


if __name__ == "__main__":
    unittest.main()
