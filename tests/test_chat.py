import json
import unittest
from unittest.mock import Mock, patch

from memoire_jeu import Conversation, Message
from service import SendReceipt, Service, Tab


def message(identifier, text="Hello", sender="self", kind="chat"):
    return Message(identifier, "", text, "12:00", None, sender, kind)


def conversation(key="recipient", messages=()):
    return Conversation((1, key, 100), "Peer", 0, None, None, messages)


class ChatTests(unittest.TestCase):
    def setUp(self):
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
        self.service.pending = None
        self.service.source = Mock()
        self.service.settings = Mock()
        self.service.read_chat = Mock()
        self.service.job = Mock(side_effect=AssertionError("unexpected translation"))

    @patch("service.emit")
    def test_only_changed_messages_are_sent(self, emit):
        self.tab.history = [message((str(row),)) for row in range(5000)]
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
    def test_edited_preview_sent_as_written_without_translation(self, reply, emit):
        reply.return_value.hwnd = 1
        self.service.process({"action": "send_preview", "key": "recipient",
                              "source": "Tu viens ?", "text": "Want to join me?"})
        emit.assert_called_with("commit", key="recipient", hwnd=1, text="Want to join me?")
        self.service.job.assert_not_called()
        self.service.process({"action": "send_preview", "key": "recipient",
                              "source": "Tu viens ?", "text": "/roll100"})
        self.assertEqual(emit.call_args.args[0], "failed")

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

    def test_game_commands_can_confirm_from_own_local_echo(self):
        chat = conversation()
        action = SendReceipt("recipient", 1, "/me waves", set(), 20, None)
        roll = SendReceipt("recipient", 1, "/roll100", set(), 20, None)
        self.assertTrue(action.matches(message((10, 20), "waves", kind="emote"), chat, "self"))
        self.assertTrue(roll.matches(message((10, 21), "rolls out 19 of 100", kind="roll"), chat, "self"))
        self.assertFalse(roll.matches(message((10, 22), "rolls out 19 of 100", "recipient", "roll"),
                                      chat, "self"))

    @patch("service.emit")
    @patch("service.win.key_state", return_value=0)
    def test_enter_starts_confirmation_after_the_game_consumes_the_text(self, _key_state, emit):
        reply = Mock(hwnd=1, key=self.tab.conversation.key)
        reply.check.return_value = conversation(messages=(message(("existing",)),))
        self.service.prepare_send("recipient", "Hello", reply)
        self.service.commit("recipient")
        for _ in range(4):
            self.service.advance_send(self.service.sending.ready_at)
        reply.submit.assert_called_once_with("Hello")
        emit.assert_called_once_with("commit", key="recipient", hwnd=1, text="Hello")
        self.assertEqual(self.service.receipts, [])
        self.service.advance_send(self.service.sending.ready_at)
        self.assertIn(("existing",), self.service.receipts[0].known)
        self.assertIsNone(self.service.sending)
        emit.assert_called_with("awaiting_send", key="recipient", dispatch=1)

    @patch("service.emit")
    @patch("service.win.key_state", return_value=0)
    def test_enter_retries_once_only_while_the_game_field_still_contains_the_text(self, _keys, emit):
        reply = Mock(hwnd=1, key=self.tab.conversation.key)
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
        self.assertEqual(self.service.receipts, [])
        self.assertEqual(emit.call_args.args[0], "failed")

    @patch("service.emit")
    @patch("service.Reply")
    def test_pending_confirmation_does_not_block_the_next_send(self, reply, emit):
        reply.return_value.hwnd = 1
        self.service.receipts = [SendReceipt("recipient", 1, "Hello", set(), 20, None, 1)]
        self.service.process({"action": "send_preview", "key": "recipient",
                              "source": "Salut", "text": "Hi"})
        emit.assert_called_with("commit", key="recipient", hwnd=1, text="Hi")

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


if __name__ == "__main__":
    unittest.main()
