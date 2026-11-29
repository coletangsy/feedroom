"""Persist one publishing journal per account with conditional writes."""

from contextlib import closing
import json
from pathlib import Path
import sqlite3


class JournalError(RuntimeError):
    pass


class LocalJournal:
    def __init__(self, path: Path, account: str):
        self.path = path
        self.account = account
        path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("CREATE TABLE IF NOT EXISTS journals (account TEXT PRIMARY KEY, revision INTEGER NOT NULL, body TEXT NOT NULL)")

    def read(self) -> tuple[dict, str | None]:
        with closing(sqlite3.connect(self.path)) as db:
            row = db.execute("SELECT body, revision FROM journals WHERE account = ?", (self.account,)).fetchone()
        return (json.loads(row[0]), str(row[1])) if row else ({}, None)

    def write(self, posts: dict, revision: str | None) -> bool:
        body = json.dumps(posts, ensure_ascii=False)
        with closing(sqlite3.connect(self.path)) as db, db:
            if revision is None:
                cursor = db.execute("INSERT INTO journals VALUES (?, 1, ?) ON CONFLICT(account) DO NOTHING", (self.account, body))
            else:
                cursor = db.execute("UPDATE journals SET body = ?, revision = revision + 1 WHERE account = ? AND revision = ?", (body, self.account, revision))
            return cursor.rowcount == 1
