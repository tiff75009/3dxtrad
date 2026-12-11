import hashlib
import json
import sqlite3
from contextlib import closing

from fournisseurs import CONFIG, dpapi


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
        if not messages or not self.path.is_file():
            return {}
        keys = {}
        for message in messages:
            keys.setdefault(self.key(partner, message), []).append(message.key)
        translations = {}
        with closing(sqlite3.connect(self.path, timeout=1)) as db:
            for fingerprint, message_keys in keys.items():
                row = db.execute("SELECT translation FROM translations WHERE key = ?", (fingerprint,)).fetchone()
                if row:
                    try:
                        text = dpapi(row[0], False).decode("utf-8")
                    except (OSError, UnicodeError):
                        continue
                    translations.update(dict.fromkeys(message_keys, text))
        return translations

    def save(self, partner, messages):
        if not messages:
            return
        records = [
            (self.key(partner, message), dpapi(text.encode("utf-8"), True))
            for message, text in messages
        ]
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.path, timeout=1)) as db, db:
            db.execute("CREATE TABLE IF NOT EXISTS translations (key BLOB PRIMARY KEY, translation BLOB NOT NULL)")
            db.executemany("INSERT OR REPLACE INTO translations VALUES (?, ?)", records)
