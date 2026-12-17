"""База аккаунтов (SQLite): почта, токены входа, коды, оплаченный срок, расход знаков по месяцам."""
from __future__ import annotations

import hashlib
import secrets
import sqlite3
import threading
import time

SCHEMA = """
CREATE TABLE IF NOT EXISTS accounts (
  id INTEGER PRIMARY KEY, email TEXT UNIQUE NOT NULL, created REAL NOT NULL,
  trial_until REAL NOT NULL, paid_until REAL NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS tokens (hash TEXT PRIMARY KEY, account INTEGER NOT NULL, created REAL NOT NULL);
CREATE TABLE IF NOT EXISTS codes (email TEXT PRIMARY KEY, hash TEXT NOT NULL, sent REAL NOT NULL, tries INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS usage (account INTEGER NOT NULL, month TEXT NOT NULL, chars INTEGER NOT NULL,
  PRIMARY KEY (account, month));
"""
CODE_TTL = 15 * 60
CODE_RESEND = 60
CODE_TRIES = 5


def _h(s: str) -> str:
    return hashlib.sha256(s.encode()).hexdigest()


class Store:
    def __init__(self, path: str):
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)
        self.lock = threading.Lock()

    def _one(self, sql, *args):
        with self.lock:
            row = self.db.execute(sql, args).fetchone()
        return dict(row) if row else None

    def _run(self, sql, *args):
        with self.lock, self.db:
            return self.db.execute(sql, args)

    # --- коды входа ---
    def new_code(self, email: str) -> str | None:
        old = self._one("SELECT sent FROM codes WHERE email=?", email)
        if old and time.time() - old["sent"] < CODE_RESEND:
            return None
        code = f"{secrets.randbelow(1_000_000):06d}"
        self._run("INSERT OR REPLACE INTO codes VALUES (?,?,?,0)", email, _h(email + code), time.time())
        return code

    def check_code(self, email: str, code: str) -> bool:
        row = self._one("SELECT * FROM codes WHERE email=?", email)
        if not row or time.time() - row["sent"] > CODE_TTL or row["tries"] >= CODE_TRIES:
            return False
        if not secrets.compare_digest(row["hash"], _h(email + code)):
            self._run("UPDATE codes SET tries=tries+1 WHERE email=?", email)
            return False
        self._run("DELETE FROM codes WHERE email=?", email)
        return True

    # --- аккаунты ---
    def get_or_create(self, email: str, trial_days: int) -> dict:
        acc = self._one("SELECT * FROM accounts WHERE email=?", email)
        if acc:
            return acc
        now = time.time()
        self._run("INSERT INTO accounts (email, created, trial_until) VALUES (?,?,?)", email, now,
                  now + trial_days * 86400)
        return self._one("SELECT * FROM accounts WHERE email=?", email)

    def account_by_id(self, aid: int) -> dict | None:
        return self._one("SELECT * FROM accounts WHERE id=?", aid)

    def new_token(self, aid: int) -> str:
        token = "st_" + secrets.token_urlsafe(32)
        self._run("INSERT INTO tokens VALUES (?,?,?)", _h(token), aid, time.time())
        return token

    def account_by_token(self, token: str) -> dict | None:
        return self._one("SELECT a.* FROM tokens t JOIN accounts a ON a.id=t.account WHERE t.hash=?", _h(token))

    def extend(self, aid: int, days: int) -> None:
        acc = self.account_by_id(aid)
        start = max(time.time(), acc["paid_until"])
        self._run("UPDATE accounts SET paid_until=? WHERE id=?", start + days * 86400, aid)

    # --- расход ---
    @staticmethod
    def _month(trial: bool = False) -> str:
        return "trial" if trial else time.strftime("%Y-%m")

    def add_usage(self, aid: int, chars: int) -> None:
        acc = self.account_by_id(aid)
        trial = acc["paid_until"] <= time.time()
        self._run("INSERT INTO usage VALUES (?,?,?) ON CONFLICT(account, month) DO UPDATE SET chars=chars+excluded.chars",
                  aid, self._month(trial), chars)

    def usage(self, aid: int, trial: bool = False) -> int:
        row = self._one("SELECT chars FROM usage WHERE account=? AND month=?", aid, self._month(trial))
        return row["chars"] if row else 0
