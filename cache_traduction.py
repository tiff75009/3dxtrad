import hashlib
import json
import sqlite3
from contextlib import closing
from itertools import batched

from fournisseurs import CONFIG, dpapi
from messages_jeu import color_tags


class TranslationCache:
    def __init__(self, path=None):
        self.path = path or CONFIG.with_name("traductions.sqlite3")

    @staticmethod
    def key(partner, message):
        # Stable across restarts. Include the source text so an edited message
        # does not inherit an older translation.
        original = json.dumps([partner, message.text], ensure_ascii=False).encode("utf-8")
        return hashlib.sha256(original).digest()

    def load(self, partner, messages):
        # Older engines sometimes translated the tags too. Keep usable cached
        # translations, but never let broken markup replace a colored original.
        messages = list(messages)
        found = self._load(partner, messages, self.key, "translations")
        if found:
            for msg in messages:
                if msg.key in found and color_tags(msg.text) != color_tags(found[msg.key]):
                    del found[msg.key]
        return found

    @staticmethod
    def sent_key(partner, message):
        data = json.dumps([partner, message.key, message.sender, message.text], ensure_ascii=False)
        return hashlib.sha256(data.encode("utf-8")).digest()

    def load_sent(self, partner, messages):
        return self._load(partner, (msg for msg in messages if not msg.provisional),
                          self.sent_key, "sent_messages")

    def _load(self, partner, messages, key, table):
        if not messages or not self.path.is_file():
            return {}
        keys = {}
        for message in messages:
            keys.setdefault(key(partner, message), []).append(message.key)
        if not keys:
            return {}
        translations = {}
        with closing(sqlite3.connect(self.path, timeout=1)) as db:
            if not db.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (table,)).fetchone():
                return {}
            for batch in batched(keys, 400):
                placeholders = ",".join("?" for _ in batch)
                query = f"SELECT key, translation FROM {table} WHERE key IN ({placeholders})"
                for fingerprint, encrypted in db.execute(query, batch):
                    try:
                        text = dpapi(encrypted, False).decode("utf-8")
                    except (OSError, UnicodeError, TypeError):
                        continue
                    translations.update(dict.fromkeys(keys[fingerprint], text))
        return translations

    def save(self, partner, messages):
        self._save(partner, messages, self.key, "translations")

    def save_sent(self, partner, messages):
        stable = [(message, text) for message, text in messages if not message.provisional]
        self._save(partner, stable, self.sent_key, "sent_messages")

    def _save(self, partner, messages, key, table):
        if not messages:
            return
        records = [
            (key(partner, message), dpapi(text.encode("utf-8"), True))
            for message, text in messages
        ]
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.path, timeout=1)) as db, db:
            db.execute(f"CREATE TABLE IF NOT EXISTS {table} (key BLOB PRIMARY KEY, translation BLOB NOT NULL)")
            db.executemany(f"INSERT OR REPLACE INTO {table} VALUES (?, ?)", records)
