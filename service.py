"""Moteur du traducteur. Les échanges avec le panneau passent par des tuyaux locaux."""

import json
import queue
import sqlite3
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace

import windows as win
from cache_traduction import TranslationCache
from fournisseurs import OpenAIError, Settings, translate_openai
from memoire_jeu import GameMemory, Message
from messages_jeu import (display_text, is_roll_command, outgoing, preserve_reply_punctuation, style_local_reply,
                          translated_roll, with_sprites)
from mises_a_jour import Updater
from moteur import Translator, compact
from reponse import Reply
from windows import ChatPointer


def emit(event, **payload):
    print(json.dumps({"event": event, **payload}, ensure_ascii=True), flush=True)


def identifier(key):
    return "-".join(str(part) for part in key)


def conversation_id(chat):
    # Unity can rebuild a tab and change its button address during a receive.
    # Keep the player's ID for the panel and the full game key for Reply.
    return chat.key[1]


def incoming(message, chat, own_id):
    if chat.local:
        return bool(message.author.strip()) and (not own_id or message.sender != own_id)
    if message.sender:
        return message.sender == conversation_id(chat)
    return bool(chat.name) and message.author.strip().casefold() == chat.name.strip().casefold()


def merge_history(history, snapshot):
    """Keep confirmed history and replace provisional rows with the latest readings."""
    if not snapshot:
        return history
    # A local echo can coexist with the server copy. Two confirmed IDs still
    # represent separate messages even if the body and timestamp are identical.
    permanent = {
        (msg.sender, msg.author, msg.time, msg.text)
        for msg in snapshot if not msg.provisional
    }
    if permanent:
        snapshot = tuple(
            msg for msg in snapshot
            if not msg.provisional or (msg.sender, msg.author, msg.time, msg.text) not in permanent
        )
    snapshot_keys = {msg.key for msg in snapshot}
    if any(msg.provisional and msg.key not in snapshot_keys for msg in history):
        history = [msg for msg in history if not msg.provisional or msg.key in snapshot_keys]
    known = {msg.key: msg for msg in history}
    added = set()
    before = {}
    updated = {}
    pending = []
    for msg in snapshot:
        if msg.key in known:
            previous = known[msg.key]
            # A later read can lose the original row and retain only the excerpt.
            if previous.quote and msg.text == previous.text and (
                    msg.quote is None or
                    (not msg.quote.key and replace(previous.quote, key=None) == msg.quote)):
                msg = replace(msg, quote=previous.quote)
            if msg.content != previous.content:
                updated[msg.key] = msg
            if pending:
                before.setdefault(msg.key, []).extend(pending)
                pending = []
        elif msg.key not in added:
            pending.append(msg)
            added.add(msg.key)
    if not before and not pending and not updated:
        return history
    result = []
    for msg in history:
        result.extend(before.get(msg.key, ()))
        result.append(updated.get(msg.key, msg))
    result.extend(pending)
    return result


def commands(events):
    for line in sys.stdin:
        try:
            data = json.loads(line)
            if isinstance(data, dict):
                events.put(("command", data))
        except ValueError:
            continue
    events.put(("quit", None))


@dataclass
class Tab:
    conversation: object
    last_seen: float = 0.0
    history: list = field(default_factory=list)
    seen: set = field(default_factory=set)
    token: int = 0
    retry_after: float = 0.0
    failures: dict = field(default_factory=dict)
    live_error: str = ""
    requested: set = field(default_factory=set)
    in_flight: set = field(default_factory=set)
    translated: dict = field(default_factory=dict)
    sent_source: dict = field(default_factory=dict)
    revision: int = 0
    last_snapshot: tuple = ()
    available: bool = True
    checked_live: tuple | None = None


@dataclass
class SendReceipt:
    key: str
    hwnd: int
    text: str
    known: set
    deadline: float
    local_tab: Tab | None
    dispatch: int = 0
    quote_key: tuple | None = None
    source_text: str = ""

    def matches(self, message, chat, own_id):
        if message.key in self.known or not message.sender:
            return False
        if self.quote_key and (not message.quote or message.quote.key != self.quote_key):
            return False
        # 3DXChat can display our /me and dice commands as local rows without a server ID.
        if message.provisional and (message.kind == "chat" or not own_id):
            return False
        if own_id:
            if message.sender != own_id:
                return False
        elif chat.local or incoming(message, chat, own_id):
            return False
        if is_roll_command(self.text):
            return message.kind == "roll" and translated_roll(message.text) is not None
        if self.text.startswith("/me "):
            return message.kind == "emote" and compact(message.text) == compact(self.text[4:])
        return message.kind == "chat" and compact(message.text) == compact(self.text)


@dataclass
class SendAttempt:
    key: str
    text: str
    reply: Reply
    step: int
    ready_at: float
    receipt: SendReceipt | None = None
    retried: bool = False
    quote_deadline: float | None = None
    source_text: str = ""
    focus_deadline: float | None = None
    click_fallback: bool = False
    fill_deadline: float | None = None
    key_deadline: float | None = None
    switch_deadline: float | None = None


@dataclass
class ProfileRequest:
    key: str
    name: str
    message: Message | None
    deadline: float
    pointer: ChatPointer
    panel: int = 0
    step: str = "locate"


class Service:
    def __init__(self):
        self.events = queue.Queue()
        self.worker = ThreadPoolExecutor(max_workers=1)
        self.live_worker = ThreadPoolExecutor(max_workers=1)
        self.update_worker = ThreadPoolExecutor(max_workers=1)
        self.updater = Updater()
        self.cancelled = threading.Event()
        self.engine = Translator()
        self.live_engine = Translator()
        self.settings = Settings.load()
        self.cache = TranslationCache()
        self.cache_problem = False
        self.source = None
        self.hwnd = None
        self.snapshot = None
        self.last_view = None
        self.published_tabs = {}
        self.connecting = False
        self.connection_cancel = threading.Event()
        self.reconnect_after = 0.0
        self.pending = None
        self.translating_reply = None
        self.receipts = []
        self.dispatch = 0
        self.sending = None
        self.profile = None
        self.hotkey_thread = None
        self.live_running = False
        self.live_blocked = ""
        self.last_live_tab = None
        self.tabs = {}
        self.live_tabs = {}
        self.open_keys = set()
        self.closed_tabs = set()
        self.reopen_mouse_down = False
        self.active_tab_rect = None
        self.own_id = ""
        self.emojis_sent = False

    def job(self, callback, *args):
        future = self.worker.submit(callback, *args)
        future.add_done_callback(lambda future: self.events.put(("done", future)))

    def connect(self, hwnd, game, cancelled):
        source = None
        try:
            if not cancelled.is_set() and win.matches_game(hwnd, game):
                source = GameMemory(hwnd)
                if source.locate(cancelled) and not cancelled.is_set():
                    return ("connected", source, cancelled)
        except BaseException:
            if source:
                source.close()
            if not cancelled.is_set():
                raise
        else:
            if source:
                source.close()
        return ("connected", None, cancelled)

    def detach(self):
        self.connection_cancel.set()
        self.connection_cancel = threading.Event()
        self.connecting = False
        if self.source:
            self.source.close()
        self.source = self.hwnd = self.snapshot = None
        self.emojis_sent = False
        self.tabs.clear()
        self.open_keys.clear()
        self.live_tabs.clear()
        self.closed_tabs.clear()
        self.last_live_tab = self.active_tab_rect = None
        self.reopen_mouse_down = False
        self.own_id = self.live_blocked = ""
        self.reconnect_after = 0.0
        self.last_view = None
        self.published_tabs.clear()

    def find_game(self):
        if self.pending or self.sending or self.profile or self.translating_reply or self.receipts:
            return
        game = self.settings.game
        hwnd = win.game_window(game, self.hwnd)
        changed = self.hwnd != hwnd
        if changed:
            self.detach()
            self.hwnd = hwnd
            self.publish()
        if hwnd and not self.connecting and self.source is None and time.monotonic() >= self.reconnect_after:
            self.connecting = True
            emit("notice", text="Connexion à 3DXChat…")
            self.job(self.connect, hwnd, game, self.connection_cancel)
        elif changed and not hwnd:
            emit("notice", text="Ouvre 3DXChat et rejoins une room.")

    def read_chat(self):
        frame = win.client(self.hwnd) if self.source and self.closed_tabs else None
        self.snapshot, snapshots = self.source.conversations(None) if self.source else (None, ())
        self.refresh_active_tab_rect(frame)
        if self.source and not self.emojis_sent and (emojis := self.source.emojis()):
            self.emojis_sent = True
            emit("emojis", entries=emojis)
        # A rebuilt PM can momentarily have two panels. Only use one snapshot
        # per recipient per poll, preferring the panel verified as visible.
        chats = {}
        for chat in snapshots:
            key = conversation_id(chat)
            if key not in chats or len(chat.messages) > len(chats[key].messages):
                chats[key] = chat
        if self.snapshot:
            chats[conversation_id(self.snapshot)] = self.snapshot
        if not self.own_id:
            authors = {msg.sender for chat in chats.values() if not chat.local for msg in chat.messages
                       if msg.sender and msg.sender != chat.key[1] and msg.author
                       and msg.author.strip().casefold() != chat.name.strip().casefold()}
            if not authors and self.source:
                name = self.source.own_nickname().strip().casefold()
                if name:
                    authors = {msg.sender for chat in chats.values() if chat.local for msg in chat.messages
                               if msg.sender and msg.author.strip().casefold() == name}
            if len(authors) == 1:
                self.own_id = authors.pop()
        now = time.monotonic()
        self.open_keys = set()
        for key, chat in chats.items():
            self.open_keys.add(key)
            tab = self.tabs.get(key) or self.live_tabs.get(key)
            is_live = key in self.live_tabs
            # The game can reuse the Local panel for a new room. A complete
            # replacement of its message list starts a new conversation.
            snapshot = tuple((msg.key, *msg.content) for msg in chat.messages)
            available = not chat.local or self.source.local_available(chat)
            replaced = (chat.local and tab and tab.last_snapshot and snapshot
                        and tab.last_snapshot != snapshot
                        and not {row[0] for row in tab.last_snapshot}.intersection(row[0] for row in snapshot)
                        and not any(old.provisional and old.content == new.content
                                    for old in tab.history[-12:] for new in chat.messages if not new.provisional))
            if tab is None or replaced or (chat.local and tab.available != available):
                tab = Tab(chat)
                if is_live:
                    self.live_tabs[key] = tab
            self.tabs[key] = tab
            tab.available = available
            tab.last_seen = now
            tab.conversation = chat
            if not available:
                continue
            if snapshot == tab.last_snapshot:
                continue
            tab.last_snapshot = snapshot
            old_history = tab.history
            tab.history = merge_history(old_history, chat.messages)
            if tab.history is old_history:
                continue
            tab.revision += 1
            known = {msg.key: (msg.text, msg.kind) for msg in old_history}
            current_keys = {msg.key for msg in tab.history}
            removed_keys = known.keys() - current_keys
            retired_actions = [msg for msg in old_history if msg.key in removed_keys
                               and msg.provisional and msg.key in tab.sent_source] if removed_keys else []
            promoted = []
            if retired_actions:
                for msg in tab.history:
                    if msg.provisional or msg.key in known:
                        continue
                    candidates = [old for old in retired_actions if old.content == msg.content]
                    if len(candidates) == 1:
                        old = candidates[0]
                        retired_actions.remove(old)
                        promoted.append((msg, tab.sent_source[old.key]))
            for removed in removed_keys:
                tab.translated.pop(removed, None)
                tab.sent_source.pop(removed, None)
                tab.failures.pop(removed, None)
                tab.requested.discard(removed)
                tab.seen.discard(removed)
            new = [msg for msg in tab.history if known.get(msg.key) != (msg.text, msg.kind)]
            for msg in new:
                tab.translated.pop(msg.key, None)
                tab.sent_source.pop(msg.key, None)
                tab.failures.pop(msg.key, None)
                tab.seen.discard(msg.key)
            try:
                cached = {}
                if self.settings.partner_for(key) != self.settings.language:
                    cached = self.cache.load(self.translation_namespace(key), [
                        msg for msg in new if msg.kind != "roll" and incoming(msg, chat, self.own_id)
                    ])
                tab.translated.update(cached)
                tab.seen.update(cached)
                stable_messages = [msg for msg in new if msg.kind != "roll" and not msg.provisional
                                   and msg.sender and (not self.own_id or msg.sender == self.own_id)]
                if stable_messages:
                    tab.sent_source.update(self.cache.load_sent(self.settings.channel_key(key), stable_messages))
            except (OSError, sqlite3.Error):
                self.cache_warning()
            if promoted:
                self.remember_sent(key, tab, promoted)
        # A partial read during a UI rebuild should not switch the selected MP.
        self.tabs = {key: tab for key, tab in self.tabs.items() if now - tab.last_seen < 1.5}
        self.confirm_reply(chats, now)
        self.publish()
        self.update_live()

    def translate_backlog(self):
        return self.settings.provider == "openai" and self.settings.cloud_backlog

    def incoming_direction(self, channel):
        return f"{self.settings.partner_for(channel)}-{self.settings.language}"

    def translation_namespace(self, channel):
        direction = self.incoming_direction(channel)
        channel = self.settings.channel_key(channel)
        return channel if direction == "en-fr" else (channel, direction)

    def reset_language_pair(self, key, tab):
        tab.token += 1
        tab.revision += 1
        tab.failures.clear()
        tab.retry_after = 0
        tab.live_error = ""
        tab.in_flight.clear()
        tab.requested.clear()
        tab.translated.clear()
        source, target = self.incoming_direction(key).split("-")
        if source != target:
            try:
                tab.translated = self.cache.load(self.translation_namespace(key), [
                    msg for msg in tab.history if msg.kind != "roll" and incoming(msg, tab.conversation, self.own_id)
                ])
            except (OSError, sqlite3.Error):
                self.cache_warning()
        tab.seen = set(tab.translated) if self.translate_backlog() else {msg.key for msg in tab.history}

    def update_live(self):
        if self.live_running or self.live_blocked:
            return
        now = time.monotonic()
        keys = list(self.tabs)
        if self.last_live_tab in keys:
            start = keys.index(self.last_live_tab) + 1
            keys = keys[start:] + keys[:start]
        batch_size = 1 if self.settings.provider == "openai" else 4
        for key in keys:
            tab = self.tabs[key]
            direction = self.incoming_direction(key)
            source, target = direction.split("-")
            if not tab.available or source == target or now < tab.retry_after or key not in self.open_keys:
                continue
            live = key in self.live_tabs
            if not live and not tab.requested:
                continue
            scan = (tab.revision, self.own_id)
            if not tab.requested and tab.checked_live == scan:
                continue
            unseen = []
            for msg in reversed(tab.history):
                if (msg.key in tab.requested or live and msg.key not in tab.seen) and (
                        msg.kind != "roll" and incoming(msg, tab.conversation, self.own_id)):
                    unseen.append(msg)
                    if len(unseen) == batch_size:
                        break
            if not unseen:
                if live:
                    tab.checked_live = scan
                continue
            self.live_running = True
            self.last_live_tab = key
            tab.in_flight = {msg.key for msg in unseen}
            future = self.live_worker.submit(self.translate_live, key, tab, tab.token, unseen, self.settings, direction)
            future.add_done_callback(lambda future: self.events.put(("done", future)))
            self.publish()
            break

    def translate(self, text, direction, settings, engine, *, outgoing=False):
        if settings.provider == "openai":
            return translate_openai(settings, text, direction, outgoing=outgoing)
        return engine.translate(text, direction)

    def translate_reply(self, text, settings):
        source, target = settings.language, settings.partner_language
        if source == target:
            return text
        translated = self.translate(text, f"{source}-{target}", settings, self.engine, outgoing=True)
        if isinstance(text, list):
            return [preserve_reply_punctuation(src, dst, settings.reply_tone)
                    for src, dst in zip(text, translated, strict=True)]
        if settings.provider == "local" and target == "en":
            translated = style_local_reply(translated, settings.reply_tone)
        return preserve_reply_punctuation(text, translated, settings.reply_tone)

    def cache_warning(self):
        if not self.cache_problem:
            self.cache_problem = True
            emit("notice", text="Cache sur disque indisponible. Les traductions restent en mémoire.")

    def remember_sent(self, key, tab, messages):
        tab.sent_source.update((msg.key, text) for msg, text in messages)
        tab.revision += 1
        try:
            self.cache.save_sent(self.settings.channel_key(key), messages)
        except (OSError, sqlite3.Error):
            self.cache_warning()

    def remember(self, tab, translations):
        if translations:
            tab.revision += 1
            known = {msg.text: text for msg, text in translations}
            keys = {msg.key for msg, _ in translations}
            for msg in tab.history:
                if msg.kind != "roll" and msg.text in known and (
                        msg.key in keys or incoming(msg, tab.conversation, self.own_id)):
                    tab.translated[msg.key] = known[msg.text]
                    tab.seen.add(msg.key)
                    tab.requested.discard(msg.key)
                    tab.failures.pop(msg.key, None)
            try:
                self.cache.save(self.translation_namespace(tab.conversation.key[1]), translations)
            except (OSError, sqlite3.Error):
                self.cache_warning()

    def translate_live(self, key, tab, token, messages, settings, direction):
        outcomes = []
        translations = {}
        for msg in messages:
            try:
                if msg.text not in translations:
                    translations[msg.text] = with_sprites(
                        msg.text, lambda phrase: self.translate(phrase, direction, settings, self.live_engine),
                        batch=settings.provider == "openai")
                outcomes.append((msg, translations[msg.text], None))
            except (RuntimeError, ValueError, OSError) as exc:
                outcomes.append((msg, "", exc))
        return "live", key, tab, token, outcomes

    def publish(self):
        active = conversation_id(self.snapshot) if self.snapshot else ""
        view = (active, self.hwnd, self.live_blocked, tuple(self.tabs))
        removed = self.published_tabs.keys() - self.tabs.keys()
        for key in removed:
            del self.published_tabs[key]
        changes = []
        for key, tab in self.tabs.items():
            translating = tab.requested | tab.in_flight
            partner = self.settings.partner_for(key)
            meta = (tab.conversation.name, tab.conversation.local, key in self.live_tabs,
                    tab.live_error, translating, partner, tab.available)
            previous = self.published_tabs.get(key)
            same_tab = previous is not None and previous[0] is tab
            if same_tab and previous[1:4] == (tab.revision, self.own_id, meta):
                continue
            old_order, old_rows = previous[4:] if same_tab else ([], {})
            order, rows = old_order, old_rows
            update = dict(zip(("name", "local", "live", "live_error"), meta[:4]))
            update.update(key=key, translating=sorted(map(identifier, translating)), partner_language=partner,
                          available=tab.available)
            if not same_tab or previous[1:3] != (tab.revision, self.own_id):
                order = []
                rows = {}
                changed_rows = []
                quoted_keys = {msg.quote.key for msg in tab.history if msg.quote and msg.quote.key}
                originals = {msg.key: msg for msg in tab.history if msg.key in quoted_keys} if quoted_keys else {}
                for msg in tab.history:
                    mid = identifier(msg.key)
                    order.append(mid)
                    quote = msg.quote
                    quoted_text = quote.text if quote else ""
                    if quote and (original := originals.get(quote.key)) and original.text == quote.text:
                        quoted_text = (translated_roll(original.text, self.settings.language) if original.kind == "roll"
                                       else tab.sent_source.get(original.key)
                                       or tab.translated.get(original.key)) or quoted_text
                    quotable = not msg.provisional and msg.kind != "roll" and bool(msg.author and msg.sender)
                    source_text = tab.sent_source.get(msg.key)
                    received = not source_text and incoming(msg, tab.conversation, self.own_id)
                    translation = (translated_roll(msg.text, self.settings.language) if msg.kind == "roll"
                                   else tab.translated.get(msg.key) if received else source_text)
                    row = (msg.author, msg.time, msg.text, msg.kind, translation,
                           received, quote, quoted_text, quotable)
                    rows[mid] = row
                    if old_rows.get(mid) != row:
                        author, stamp, text, kind, translation, received = row[:6]
                        payload = {"id": mid, "author": author, "time": stamp, "text": display_text(text),
                                   "kind": kind, "incoming": received,
                                   "translation": display_text(translation)}
                        if quotable:
                            payload["quotable"] = True
                        if quote:
                            payload["quote"] = {"author": quote.author, "time": quote.time,
                                                "text": display_text(quoted_text)}
                        changed_rows.append(payload)
                update["messages"] = changed_rows
                if not same_tab:
                    update["reset"] = True
                elif order[:len(old_order)] != old_order:
                    update["order"] = order
                    update["removed"] = list(old_rows.keys() - rows.keys())
            self.published_tabs[key] = (tab, tab.revision, self.own_id, meta, order, rows)
            changes.append(update)
        if view == self.last_view and not changes:
            return
        self.last_view = view
        emit("chat_delta", active=active, hwnd=self.hwnd or 0, live_blocked=self.live_blocked,
             keys=list(self.tabs), tabs=changes)

    def refresh_active_tab_rect(self, frame):
        snapshot = self.snapshot
        if self.source and frame and snapshot and conversation_id(snapshot) in self.closed_tabs:
            self.active_tab_rect = self.source.screen_rect(self.source.transform_of(snapshot.key[2]), frame, {})
        else:
            self.active_tab_rect = None

    def poll_game_tab(self):
        snapshot = self.snapshot
        if not (snapshot and self.active_tab_rect and win.foreground() == self.hwnd):
            self.reopen_mouse_down = False
            return
        state = win.key_state(0x01)
        down = state < 0
        clicked = (down or bool(state & 1)) and not self.reopen_mouse_down
        self.reopen_mouse_down = down
        if not clicked:
            return
        frame = win.client(self.hwnd)
        point = win.pointer()
        if not frame or not frame.contains(point) or win.at(point) != self.hwnd:
            return
        if self.active_tab_rect.contains(point):
            emit("game_tab", key=conversation_id(snapshot))

    def process(self, command):
        action = command.get("action")
        if action not in ("settings", "check_update", "download_update") and (
                command.get("game", self.settings.game) != self.settings.game
                or command.get("window", self.hwnd or 0) != (self.hwnd or 0)):
            if action in ("send", "commit"):
                emit("failed", text="Le canal a changé. Ton brouillon est conservé.")
            return
        if action == "profile":
            self.request_profile(command.get("key"), command.get("id"), command.get("panel", 0))
            return
        if action in {"check_update", "download_update"}:
            version = command.get("version")
            if not isinstance(version, str):
                return
            if action == "check_update":
                future = self.update_worker.submit(self.updater.check, version)
            else:
                expected = command.get("expected")
                if not isinstance(expected, str):
                    return
                def progress(received, total):
                    self.events.put(("update_progress", (received, total)))

                future = self.update_worker.submit(self.updater.download, version, expected, progress)
            future.add_done_callback(lambda future: self.events.put(("update_done", future)))
            return
        if action == "watch_closed_tabs":
            keys = command.get("keys")
            if isinstance(keys, list):
                self.closed_tabs = {key for key in keys if isinstance(key, str)}
                self.refresh_active_tab_rect(win.client(self.hwnd) if self.source else None)
                if not self.closed_tabs:
                    self.reopen_mouse_down = False
            return
        if action == "settings":
            switching = command.get("game", self.settings.game) != self.settings.game
            if switching and (self.pending or self.sending or self.profile or self.translating_reply or self.receipts):
                emit("settings_error", text="Attends la fin de l’action avant de changer de jeu.")
                return
            try:
                settings = self.settings.update(command)
            except (RuntimeError, ValueError, OSError) as exc:
                emit("settings_error", text=str(exc))
                return
            previous = self.settings
            self.settings = settings
            if switching:
                self.detach()
                emit("settings", saved=True, **settings.public())
                self.publish()
                self.find_game()
                if not self.hwnd:
                    emit("notice", text="Ouvre 3DXChat et rejoins une room.")
                return
            for key, tab in (self.live_tabs | self.tabs).items():
                if settings.language != previous.language or settings.partner_for(key) != previous.partner_for(key):
                    self.reset_language_pair(key, tab)
            if (settings.provider, settings.model, settings.protected_key, settings.cloud_backlog) != (
                    previous.provider, previous.model, previous.protected_key, previous.cloud_backlog):
                self.live_blocked = ""
                for tab in (self.live_tabs | self.tabs).values():
                    tab.token += 1
                    tab.checked_live = None
                    tab.retry_after = 0
                    tab.in_flight.clear()
                    tab.seen.difference_update(tab.failures)
                    tab.failures.clear()
                    tab.live_error = ""
                    if self.translate_backlog() and not (previous.provider == "openai" and previous.cloud_backlog):
                        tab.seen = set(tab.translated)
            emit("settings", saved=True, **self.settings.public())
            self.publish()
            self.update_live()
            return
        if action == "partner_language":
            key = command.get("key")
            tab = self.tabs.get(key) if isinstance(key, str) else None
            if not tab:
                return
            language = command.get("language")
            if language == self.settings.partner_for(key):
                return
            try:
                self.settings = self.settings.with_partner(key, language)
            except (ValueError, OSError) as exc:
                emit("notice", text=str(exc))
                return
            self.reset_language_pair(key, tab)
            self.publish()
            self.update_live()
            return
        if action == "translate_messages":
            tab = self.tabs.get(command.get("key"))
            ids = command.get("ids")
            if not tab or not isinstance(ids, list):
                return
            if self.settings.partner_for(command.get("key")) == self.settings.language:
                return
            selected = {value for value in ids if isinstance(value, str)}
            for msg in tab.history:
                if (msg.kind != "roll" and identifier(msg.key) in selected and incoming(msg, tab.conversation, self.own_id)
                        and msg.key not in tab.translated and msg.key not in tab.requested):
                    tab.failures.pop(msg.key, None)
                    tab.requested.add(msg.key)
            self.publish()
            self.update_live()
            return
        if action == "retry_live":
            self.live_blocked = ""
            tab = self.tabs.get(command.get("key"))
            if tab:
                tab.checked_live = None
                tab.retry_after = 0
                tab.seen.difference_update(tab.failures)
                if command.get("key") not in self.live_tabs:
                    tab.requested.update(tab.failures)
                tab.failures.clear()
                tab.live_error = ""
            self.publish()
            self.update_live()
            return
        if action == "live":
            key = command.get("key")
            tab = self.tabs.get(key) or self.live_tabs.get(key)
            enabled = command.get("enabled") is True
            if tab and (key in self.live_tabs) != enabled:
                if enabled:
                    self.live_tabs[key] = tab
                    tab.checked_live = None
                    if not self.translate_backlog():
                        tab.seen.update(msg.key for msg in tab.history)
                    else:
                        tab.seen = set(tab.translated)
                else:
                    self.live_tabs.pop(key, None)
                self.publish()
                self.update_live()
            return
        if action == "commit":
            self.commit(command.get("key"))
            return
        if action == "cancel":
            self.pending = None
            return
        if action != "send":
            return
        if self.pending or self.sending or self.profile or self.translating_reply:
            emit("failed", text="L’envoi précédent est encore en cours.")
            return
        source_text = command.get("text", "").strip()
        text = compact(source_text)
        if not text:
            emit("failed", text="Écris un message ou ajoute un émoji.")
            return
        self.read_chat()
        destination = command.get("key")
        target = self.tabs.get(destination)
        if not target or destination not in self.open_keys:
            emit("failed", text="Cette discussion n’est plus ouverte dans le jeu.")
            return
        if not target.available:
            emit("failed", text="L’onglet Local n’est pas visible dans le jeu.")
            return
        reply = Reply(self.source, self.hwnd, target.conversation)
        quote_id = command.get("quote_id")
        if quote_id is not None:
            quoted = next((msg for msg in target.history if not msg.provisional and
                           identifier(msg.key) == quote_id and msg.kind != "roll"
                           and msg.author and msg.sender), None)
            if not quoted or is_roll_command(text):
                emit("failed", text="Cette citation n’est pas disponible pour ce message.")
                return
            reply.quote_key = quoted.key
        if is_roll_command(text):
            self.prepare_send(destination, text, reply)
            return
        settings = replace(self.settings, partner_language=self.settings.partner_for(destination))
        if settings.language == settings.partner_language:
            self.prepare_send(destination, outgoing(text, lambda phrase: phrase), reply, source_text)
            return
        self.translating_reply = reply
        reply.target_tab = target
        reply.direction = self.incoming_direction(destination)

        def translate_draft():
            try:
                translated = outgoing(text, lambda phrase: self.translate_reply(phrase, settings),
                                      batch=settings.provider == "openai")
            except (RuntimeError, ValueError, OSError) as exc:
                return "reply_error", reply, str(exc)
            return "reply", destination, translated, reply, source_text

        self.job(translate_draft)

    def finish_job(self, result):
        if result[0] == "connected":
            if result[2] is not self.connection_cancel:
                if result[1]:
                    result[1].close()
                return
            self.connecting = False
            self.source = result[1]
            self.reconnect_after = time.monotonic() + 5.0
            emit("notice", text="")
            self.read_chat()
            return
        if result[0] == "live":
            self.live_running = False
            _, key, tab, token, outcomes = result
            if (self.tabs.get(key) or self.live_tabs.get(key)) is tab and token == tab.token:
                tab.in_flight.clear()
                translations = []
                current = {msg.key: (msg.text, msg.kind) for msg in tab.history}
                for msg, translated, error in outcomes:
                    if current.get(msg.key) != (msg.text, msg.kind):
                        continue
                    if error is None:
                        tab.seen.add(msg.key)
                        tab.requested.discard(msg.key)
                        tab.failures.pop(msg.key, None)
                        if translated:
                            translations.append((msg, translated))
                        continue
                    if isinstance(error, OpenAIError) and error.blocked:
                        self.live_blocked = str(error)
                        break
                    attempts = tab.failures.get(msg.key, 0) + 1
                    tab.failures[msg.key] = attempts
                    if isinstance(error, OpenAIError) and error.retry_after is not None and attempts < 3:
                        tab.retry_after = time.monotonic() + error.retry_after * attempts
                        tab.live_error = "OpenAI indisponible. Nouvelle tentative en cours."
                        continue
                    tab.live_error = str(error)
                    tab.seen.add(msg.key)
                    tab.requested.discard(msg.key)
                self.remember(tab, translations)
                if not tab.failures:
                    tab.live_error = ""
            self.publish()
            self.update_live()
            return
        if result[0] == "reply_error":
            if self.translating_reply is result[1]:
                self.translating_reply = None
                emit("failed", text=result[2])
            return
        _, key, text, reply, source_text = result
        if self.translating_reply is not reply:
            return
        self.translating_reply = None
        self.read_chat()
        if not self.valid_target(key, reply) or reply.key != self.tabs[key].conversation.key:
            emit("failed", text="Le canal a changé. Ton brouillon est conservé.")
            return
        if not text or (text.startswith("/") and not text.startswith("/me ")):
            emit("failed", text="La traduction est vide ou commence par une commande du jeu.")
        else:
            self.prepare_send(key, text, reply, source_text)

    def prepare_send(self, key, text, reply, source_text=""):
        reply.target_tab = self.tabs.get(key)
        reply.direction = self.incoming_direction(key)
        self.pending = key, text, reply, time.monotonic() + 5.0, source_text
        emit("commit", key=key, hwnd=reply.hwnd)

    def valid_target(self, key, reply):
        tab = self.tabs.get(key)
        return (tab is not None and tab is reply.target_tab and tab.available and key in self.open_keys
                and self.hwnd == reply.hwnd
                and win.matches_game(self.hwnd, self.settings.game)
                and self.incoming_direction(key) == reply.direction)

    def request_profile(self, key, message_id, panel=0):
        if self.profile or self.pending or self.sending or self.translating_reply:
            emit("notice", text="Une action est déjà en cours dans 3DXChat.")
            return
        tab = self.tabs.get(key) if isinstance(key, str) else None
        if not self.source or not tab or key not in self.open_keys:
            emit("notice", text="Ouvre cette discussion dans 3DXChat.")
            return
        message = None
        name = tab.conversation.name
        if tab.conversation.local:
            message = next((msg for msg in tab.history if identifier(msg.key) == message_id), None)
            if not message or not message.author.strip() or not message.sender or message.sender == self.own_id:
                emit("notice", text="Le joueur de ce message n’est plus identifiable.")
                return
            name = message.author
        self.profile = ProfileRequest(key, name.strip(), message, time.monotonic() + 1.6,
                                      ChatPointer(self.hwnd, win), panel)

    def advance_profile(self, now):
        request = self.profile
        if request is None:
            return
        try:
            hwnd = self.hwnd
            active = win.foreground()
            if request.step == "finish":
                if now < request.deadline:
                    return
                request.pointer.restore()
                self.profile = None
                return
            if (request.step == "locate" and active != hwnd and active in (None, 0, request.panel)
                    and now < request.deadline - 1.0):
                return
            frame = win.client(hwnd) if self.source and active == hwnd and win.matches_game(hwnd, self.settings.game) else None
            if not frame:
                raise RuntimeError("3DXChat doit être au premier plan pour ouvrir un profil.")
            if request.step == "locate" and win.mouse_held() and now < request.deadline - 1.0:
                return
            if now >= request.deadline:
                raise RuntimeError("3DXChat n’a pas affiché le menu Profil du joueur.")
            menu = self.source.profile_menu(frame)
            if menu:
                name, button = menu
                if name.casefold() != request.name.casefold():
                    raise RuntimeError("Le menu du jeu affiche un autre joueur. Ferme-le et réessaie.")
                request.pointer.move(button.center, click=True)
                request.step = "finish"
                request.deadline = now + 0.1
                return
            if request.step == "menu":
                return
            _, tabs = self.source.conversations(None, include_messages=False)
            chat = next((tab for tab in tabs if conversation_id(tab) == request.key), None)
            if not chat:
                raise RuntimeError("Cette discussion n’est plus ouverte dans le jeu.")
            if request.message is None:
                if chat.name.strip().casefold() != request.name.casefold():
                    raise RuntimeError("Le joueur de ce message n’est plus identifiable.")
                point = self.profile_tab_point(frame, chat)
            else:
                current = self.source.conversation(frame, include_messages=False, allow_local=True)
                if not current or current.key != chat.key:
                    if request.step == "local":
                        return
                    rect = self.source.chat_tab_rect(chat.key, frame)
                    if not rect or not frame.contains(rect.center):
                        raise RuntimeError("L’onglet Local n’est pas visible dans le jeu.")
                    request.pointer.move(rect.center, click=True)
                    request.step = "local"
                    return
                point = self.source.profile_message_point(current, request.message, frame)
                if point is None:
                    peer = next((tab for tab in tabs if not tab.local and
                                 tab.key[1] == request.message.sender and
                                 tab.name.strip().casefold() == request.name.casefold()), None)
                    if not peer:
                        raise RuntimeError("Le message n’est plus visible dans le Local de 3DXChat.")
                    point = self.profile_tab_point(frame, peer)
            request.pointer.move(point, right=True)
            request.step = "menu"
        except (RuntimeError, ValueError, OSError) as exc:
            request.pointer.restore()
            self.profile = None
            emit("notice", text=str(exc))

    def profile_tab_point(self, frame, chat):
        rect = self.source.chat_tab_rect(chat.key, frame)
        if not rect or not frame.contains(rect.center) or rect.size[0] < 32:
            raise RuntimeError("L’onglet du joueur n’est pas visible dans le jeu.")
        return rect.x + min(22, rect.size[0] // 2), rect.center[1]

    def commit(self, key):
        pending, self.pending = self.pending, None
        if not pending or pending[0] != key or time.monotonic() > pending[3]:
            emit("failed", text="L’envoi a expiré. Ton brouillon est conservé.")
            return
        _, text, reply, _, source_text = pending
        self.sending = SendAttempt(key, text, reply, 0, time.monotonic() + 0.03, source_text=source_text)

    def advance_send(self, now):
        attempt = self.sending
        if attempt is None or now < attempt.ready_at:
            return
        key, text, reply = attempt.key, attempt.text, attempt.reply
        try:
            if attempt.receipt is None:
                if not self.valid_target(key, reply) or self.tabs[key].conversation.key != reply.key:
                    raise RuntimeError("Le canal a changé. Ton brouillon est conservé.")
                if win.key_state(0x0D) < 0:
                    if attempt.key_deadline is None:
                        attempt.key_deadline = now + 1.0
                    if now >= attempt.key_deadline:
                        raise RuntimeError("Relâche Entrée pour laisser 3DXChat valider le message.")
                    return
                attempt.key_deadline = None
            if attempt.step == 0:
                attempt.step = 1
                if reply.select():
                    attempt.switch_deadline = now + 0.7
                    attempt.ready_at = now + 0.04
                    return
            if attempt.step == 1:
                if attempt.switch_deadline is not None and not reply.selected():
                    if now >= attempt.switch_deadline:
                        raise RuntimeError("Le canal actif a changé ou n’est plus visible.")
                    attempt.ready_at = now + 0.025
                    return
                if reply.quote_key:
                    if attempt.quote_deadline is None:
                        attempt.quote_deadline = now + 1.5
                    if not reply.select_quote():
                        if now >= attempt.quote_deadline:
                            raise RuntimeError("3DXChat n’a pas activé la citation. Le brouillon a été gardé.")
                        attempt.ready_at = now + 0.03
                        return
                ready = reply.focus()
                attempt.click_fallback = bool(reply.quote_key)
                attempt.focus_deadline = now + 0.20
                attempt.ready_at = now + (0.0 if ready else 0.035)
                attempt.step = 2
                return
            if attempt.step == 2:
                if not reply.focused():
                    if now >= attempt.focus_deadline:
                        if attempt.click_fallback:
                            raise RuntimeError("Le champ de chat n’a pas pris le focus, ou il contient déjà un brouillon.")
                        reply.focus(fallback=True)
                        attempt.click_fallback = True
                        attempt.focus_deadline = now + 0.40
                    attempt.ready_at = now + 0.025
                    return
                reply.pointer.restore()
                reply.fill(text)
                attempt.fill_deadline = now + 0.7
                attempt.ready_at = now + 0.035
                attempt.step = 3
                return
            if attempt.receipt is not None:
                if reply.consumed(text):
                    self.finish_send(attempt)
                    return
                if now >= attempt.receipt.deadline:
                    if attempt.retried:
                        self.finish_send(attempt)
                        return
                    # Do not resubmit if an echo is already present despite
                    # the game leaving the text in the composer.
                    chat = reply.check(include_messages=True)
                    if any(attempt.receipt.matches(msg, chat, self.own_id) for msg in chat.messages):
                        self.finish_send(attempt)
                        return
                    if win.key_state(0x0D) < 0:
                        self.finish_send(attempt)
                        return
                    reply.submit(text)
                    attempt.retried = True
                    attempt.receipt.deadline = now + 0.35
                    attempt.ready_at = now + 0.02
                    return
                attempt.ready_at = now + 0.02
                return
            if not reply.filled(text):
                if now >= attempt.fill_deadline:
                    raise RuntimeError("Le texte dans 3DXChat a changé. Vérifie le champ dans le jeu.")
                attempt.ready_at = now + 0.025
                return
            tab = self.tabs[key]
            current = reply.check(include_messages=True)
            known = {msg.key for msg in tab.history}
            known.update(msg.key for msg in current.messages)
            reply.submit(text)
            attempt.ready_at = now + 0.02
            self.dispatch += 1
            source_text = attempt.source_text
            if text.startswith("/me "):
                source_text = source_text[3:].strip()
            attempt.receipt = SendReceipt(key, reply.hwnd, text, known, now + 0.24,
                                          tab if current.local else None, self.dispatch, reply.quote_key,
                                          source_text)
        except (RuntimeError, ValueError, OSError) as exc:
            reply.pointer.restore()
            if attempt.receipt is not None:
                # Enter may have reached the server even when focus is lost.
                self.finish_send(attempt)
                return
            self.sending = None
            emit("failed", text=str(exc), reopen=win.foreground() == self.hwnd)

    def finish_send(self, attempt):
        receipt = attempt.receipt
        receipt.deadline = time.monotonic() + 6.0
        self.receipts.append(receipt)
        self.sending = None
        emit("awaiting_send", key=receipt.key, dispatch=receipt.dispatch)

    def confirm_reply(self, chats, now):
        remaining = []
        for index, receipt in enumerate(self.receipts):
            chat = chats.get(receipt.key)
            channel_changed = (self.hwnd != receipt.hwnd or
                               (receipt.local_tab is not None
                                and self.tabs.get(receipt.key) is not receipt.local_tab))
            confirmed = None
            if not channel_changed and chat:
                confirmed = next((msg for msg in chat.messages
                                  if receipt.matches(msg, chat, self.own_id)), None)
            if confirmed:
                if receipt.source_text and (tab := self.tabs.get(receipt.key)):
                    self.remember_sent(receipt.key, tab, [(confirmed, receipt.source_text)])
                for later in self.receipts[index + 1:]:
                    if later.key == receipt.key:
                        later.known.add(confirmed.key)
                emit("sent", key=receipt.key, dispatch=receipt.dispatch)
            elif channel_changed or now >= receipt.deadline:
                emit("send_uncertain", key=receipt.key, dispatch=receipt.dispatch)
            else:
                remaining.append(receipt)
        self.receipts = remaining

    def run(self):
        emit("settings", saved=False, **self.settings.public())
        threading.Thread(target=commands, args=(self.events,), daemon=True).start()
        threading.Thread(target=win.hotkeys, args=(self.events, ((2, ord("R")),)), daemon=True).start()
        next_find = next_chat = 0.0
        try:
            while not self.cancelled.is_set():
                try:
                    timeout = 0.012 if self.active_tab_rect or self.sending or self.profile else 0.065
                    event, data = self.events.get(timeout=timeout)
                    if event == "quit":
                        break
                    if event == "command":
                        self.process(data)
                    elif event == "done":
                        self.finish_job(data.result())
                    elif event == "update_done":
                        emit("update_checked", **data.result())
                    elif event == "update_progress":
                        received, total = data
                        emit("update_progress", received=received, total=total)
                    elif event == "hotkey" and win.foreground() == self.hwnd:
                        emit("open")
                    elif event == "hotkeys":
                        self.hotkey_thread, registered = data
                        if not registered:
                            emit("notice", text="Ctrl+Alt+R est déjà pris.")
                except queue.Empty:
                    pass
                except (RuntimeError, ValueError, OSError) as exc:
                    if self.connecting:
                        self.reconnect_after = time.monotonic() + 5.0
                    self.connecting = False
                    emit("failed", text=str(exc))
                now = time.monotonic()
                previous = self.sending
                self.advance_send(now)
                if previous is not None and self.sending is None and previous.receipt is not None:
                    next_chat = now
                self.advance_profile(now)
                if now >= next_find:
                    self.find_game()
                    next_find = now + 1
                if self.source and now >= next_chat:
                    self.read_chat()
                    next_chat = now + (0.12 if self.receipts else 0.30)
                elif not self.source and self.receipts:
                    self.confirm_reply({}, now)
                if self.pending and now > self.pending[3]:
                    self.pending = None
                    emit("failed", text="L’envoi a expiré. Ton brouillon est conservé.")
                if self.closed_tabs:
                    self.poll_game_tab()
        finally:
            if self.profile:
                self.profile.pointer.restore()
            if self.sending:
                self.sending.reply.pointer.restore()
            self.cancelled.set()
            self.connection_cancel.set()
            if self.hotkey_thread:
                win.post_message(self.hotkey_thread, 0x0012, 0, 0)
            self.worker.shutdown(wait=False, cancel_futures=True)
            self.live_worker.shutdown(wait=False, cancel_futures=True)
            self.update_worker.shutdown(wait=False, cancel_futures=True)
            if self.source:
                self.source.close()


if __name__ == "__main__":
    win.enable_dpi()
    Service().run()
