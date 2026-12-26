"""Persistent, explicitly scoped metadata snapshots."""

from contextlib import closing
from dataclasses import dataclass
import json
from pathlib import Path
import sqlite3
from time import time


@dataclass(frozen=True)
class MetadataCache:
    path: Path
    configuration: str
    extensions: str
    access_identity: str
    ttl: int = 86400

    def __post_init__(self):
        if self.ttl <= 0:
            raise ValueError("Cache TTL must be positive")

    def read(self, profile, name, loader, *, refresh=False):
        identity = (profile.target, profile.publication, profile.user,
                    self.configuration, self.extensions, self.access_identity)
        if not all(identity):
            return loader()
        key = json.dumps((*identity, name), ensure_ascii=False)
        with closing(sqlite3.connect(self.path)) as db:
            db.execute("CREATE TABLE IF NOT EXISTS metadata (key TEXT PRIMARY KEY, expires REAL, value TEXT)")
            if not refresh:
                cached = db.execute("SELECT value FROM metadata WHERE key=? AND expires>?", (key, time())).fetchone()
                if cached:
                    return json.loads(cached[0])
            value = loader()
            payload = json.dumps(value, ensure_ascii=False)
            with db:
                db.execute("INSERT OR REPLACE INTO metadata VALUES (?, ?, ?)", (key, time() + self.ttl, payload))
        return value
