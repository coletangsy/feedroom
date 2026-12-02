"""Persist one publishing journal per account with conditional writes."""

from contextlib import closing
import json
from pathlib import Path
import sqlite3
from stat import S_ISREG


class JournalError(RuntimeError):
    pass


def read_posts(path: Path, account: str, *, missing_ok: bool = False) -> dict:
    """Read existing account history without initializing a journal."""
    try:
        regular_file = S_ISREG(path.stat().st_mode)
    except FileNotFoundError:
        if missing_ok:
            return {}
        regular_file = False
    if not regular_file:
        raise ValueError(f"Daily SQLite journal does not exist: {path}")

    with closing(sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)) as db:
        if missing_ok and not db.execute("SELECT 1 FROM sqlite_schema WHERE name = 'journals' COLLATE NOCASE").fetchone():
            return {}
        row = db.execute("SELECT body FROM journals WHERE account = ?", (account,)).fetchone()
    posts = json.loads(row[0]) if row else {}
    if not isinstance(posts, dict):
        raise ValueError("Expected daily posts by Hong Kong date in the SQLite journal.")
    return posts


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
