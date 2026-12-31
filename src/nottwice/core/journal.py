"""The action journal: a durable SQLite record of every action the guard handles.

Tables:
    actions  one row per action identity and occurrence, with its state. The pair
             (scope, identity, occurrence) is unique, so two workers can never create the
             same action twice.
    shown    the last status each agent session was shown for each action. The occurrence
             rule reads this.
    calls    one row per tool call the guard received, and what it decided.
    call_ids the action that each caller-given call ID asked for, so that a call which is
             run again finds it.
    pruned   for each action identity that `prune` deleted, the last occurrence it had, under
             a hash, so a later action gets a new ID and key and not the deleted one's.

A journal file is made readable by its owner only (where the system has such permissions):
it holds every argument the guard sent, apart from those a contract redacts.

Each action records its owner: the worker (one Journal object) that last worked on it. A
worker holds a lock on a file of its own (`<journal>.workers/<worker>.lock`) for as long as it
is alive, and the operating system lets go of it when the process ends, however it ends. An
unfinished action whose owner still holds its lock is being carried out, and no other worker
may touch it; one whose owner has let go was left by a crash.

Writes commit before the guard sends anything, and each commit is forced to disk, so
neither a crash nor a power cut can lose an action that may have happened (as far as the
disk keeps what it says it has written).
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import sqlite3
import threading
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .states import UNFINISHED, InvalidTransition, State, check_transition
from .values import record, record_args, restore

_SCHEMA = """
CREATE TABLE IF NOT EXISTS actions (
    action_id     TEXT PRIMARY KEY,
    scope         TEXT NOT NULL,
    tool          TEXT NOT NULL,
    identity      TEXT NOT NULL,
    occurrence    INTEGER NOT NULL,
    state         TEXT NOT NULL,
    idem_key      TEXT,
    args          TEXT NOT NULL,
    attempts      INTEGER NOT NULL DEFAULT 0,
    first_sent_at REAL,
    last_sent_at  REAL,
    result        TEXT,
    detail        TEXT NOT NULL DEFAULT '',
    session       TEXT NOT NULL,
    turn          INTEGER NOT NULL,
    created_at    REAL NOT NULL,
    updated_at    REAL NOT NULL,
    owner         TEXT,
    UNIQUE (scope, identity, occurrence)
);
CREATE TABLE IF NOT EXISTS shown (
    session   TEXT NOT NULL,
    action_id TEXT NOT NULL,
    status    TEXT NOT NULL,
    at        REAL NOT NULL,
    PRIMARY KEY (session, action_id)
);
CREATE INDEX IF NOT EXISTS shown_by_action ON shown (action_id);
CREATE TABLE IF NOT EXISTS calls (
    call_id   INTEGER PRIMARY KEY AUTOINCREMENT,
    scope     TEXT NOT NULL,
    session   TEXT NOT NULL,
    turn      INTEGER NOT NULL,
    tool      TEXT NOT NULL,
    action_id TEXT NOT NULL,
    decision  TEXT NOT NULL,
    at        REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS pruned (
    key        TEXT PRIMARY KEY,
    occurrence INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS call_ids (
    scope     TEXT NOT NULL,
    call_id   TEXT NOT NULL,
    action_id TEXT NOT NULL,
    PRIMARY KEY (scope, call_id)
);
"""


@dataclass(frozen=True)
class Action:
    action_id: str
    scope: str
    tool: str
    identity: str
    occurrence: int
    state: State
    idem_key: str | None
    args: dict[str, Any]
    attempts: int
    first_sent_at: float | None
    last_sent_at: float | None
    result: dict[str, Any] | None
    detail: str
    session: str
    turn: int
    created_at: float
    updated_at: float
    owner: str | None = None  # the worker that last worked on it


# The journal's format, kept in SQLite's user_version. Raise it, with a step in
# Journal._upgrade, whenever the tables change, so an older journal is upgraded on opening.
SCHEMA_VERSION = 1

_WORKER = re.compile(r"[0-9a-f]{32}")


class JournalTooNew(Exception):
    """The journal was written by a newer NotTwice, whose format this one cannot read."""


@dataclass
class _Turn:
    """One action's turn: the lock, and how many threads hold it or wait for it."""

    lock: threading.Lock = field(default_factory=threading.Lock)
    users: int = 0


class Busy(Exception):
    """Another worker is carrying out this action, or changed it after it was read."""

    def __init__(self, action_id: str, why: str) -> None:
        super().__init__(f"{action_id}: {why}")
        self.action_id = action_id


def _row_to_action(row: sqlite3.Row) -> Action:
    return Action(
        action_id=row["action_id"],
        scope=row["scope"],
        tool=row["tool"],
        identity=row["identity"],
        occurrence=row["occurrence"],
        state=State(row["state"]),
        idem_key=row["idem_key"],
        args=restore(json.loads(row["args"])),
        attempts=row["attempts"],
        first_sent_at=row["first_sent_at"],
        last_sent_at=row["last_sent_at"],
        result=restore(json.loads(row["result"])) if row["result"] is not None else None,
        detail=row["detail"],
        session=row["session"],
        turn=row["turn"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
        owner=row["owner"],
    )


def _create_private(path: Path) -> None:
    """Make an empty journal file that only its owner may read, unless there is one. SQLite
    gives its -wal and -shm files the same permissions."""
    with contextlib.suppress(FileExistsError):
        os.close(os.open(path, os.O_RDWR | os.O_CREAT | os.O_EXCL, 0o600))


def _pruned_key(scope: str, identity: str) -> str:
    return hashlib.sha256(f"{scope}\x1f{identity}".encode()).hexdigest()


def _bind(conn: sqlite3.Connection, scope: str, call_id: str, action_id: str) -> None:
    conn.execute(
        "INSERT OR REPLACE INTO call_ids (scope, call_id, action_id) VALUES (?, ?, ?)",
        (scope, call_id, action_id),
    )


class Journal:
    """One connection. Each operation holds a lock, so several threads may read and write.
    `holding` makes the calls for one action take turns, while calls for other actions go
    ahead; every Guard on this Journal uses it. Several processes may share the file safely."""

    def __init__(self, path: str | Path = ":memory:") -> None:
        self.path = str(path)
        self._lock = threading.RLock()  # one thread on the connection at a time
        self._turns_lock = threading.Lock()
        self._turns: dict[tuple[str, str], _Turn] = {}
        if self.path != ":memory:":
            _create_private(Path(self.path))
        self._conn = sqlite3.connect(self.path, isolation_level=None, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        if self.path != ":memory:":
            self._conn.execute("PRAGMA journal_mode=WAL")
            # A commit is on disk before the guard sends anything, so a power cut cannot
            # lose an action that may have happened. fullfsync does the same on macOS,
            # where a plain sync stops at the drive's cache.
            self._conn.execute("PRAGMA synchronous=FULL")
            self._conn.execute("PRAGMA fullfsync=ON")
        made_by = self._version()
        if made_by > SCHEMA_VERSION:
            self._conn.close()
            raise JournalTooNew(
                f"{self.path} was written by a newer NotTwice (journal format {made_by}, this "
                f"one reads up to {SCHEMA_VERSION}); upgrade NotTwice to use it"
            )
        self._conn.executescript(_SCHEMA)
        self._upgrade()
        self.worker = uuid.uuid4().hex
        self._presence: sqlite3.Connection | None = None
        self.presence_path: Path | None = None
        if self.path != ":memory:":
            self.presence_path = self._hold_path(self.worker)
            self.presence_path.parent.mkdir(mode=0o700, exist_ok=True)
            self._presence = sqlite3.connect(
                self.presence_path, isolation_level=None, check_same_thread=False
            )
            self._presence.execute("BEGIN EXCLUSIVE")  # held until this worker ends

    def _version(self) -> int:
        return int(self._conn.execute("PRAGMA user_version").fetchone()[0])

    def _upgrade(self) -> None:
        """Bring a journal made by an older NotTwice up to SCHEMA_VERSION, one step at a time,
        in one transaction: two processes opening it at once upgrade it once."""
        with self._tx() as conn:
            version = self._version()
            if version < 1:  # 0.1.0 before owners: its actions have none
                columns = {row["name"] for row in conn.execute("PRAGMA table_info(actions)")}
                if "owner" not in columns:
                    conn.execute("ALTER TABLE actions ADD COLUMN owner TEXT")
            # Add the next step here, `if version < 2: ...`, and raise SCHEMA_VERSION.
            if version < SCHEMA_VERSION:
                conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")

    def close(self) -> None:
        """Let go of the file and of this worker's lock file. Safe to call twice."""
        self._conn.close()
        if self._presence is not None:
            self._presence.close()
            self._presence = None
            if self.presence_path is not None:
                self.presence_path.unlink(missing_ok=True)

    @contextmanager
    def holding(self, scope: str, identity: str) -> Iterator[None]:
        """Wait until no other thread in this process is handling this action, and keep it
        until the block ends. Its entry is dropped when nobody waits for it, so the table does
        not grow with every action ever handled."""
        key = (scope, identity)
        with self._turns_lock:
            turn = self._turns.setdefault(key, _Turn())
            turn.users += 1
        try:
            with turn.lock:
                yield
        finally:
            with self._turns_lock:
                turn.users -= 1
                if turn.users == 0:
                    del self._turns[key]

    def _hold_path(self, worker: str) -> Path:
        return Path(f"{self.path}.workers") / f"{worker}.lock"

    def alive(self, worker: str | None) -> bool:
        """True if `worker` is another worker that is still running."""
        if worker is None or worker == self.worker or self.path == ":memory:":
            return worker == self.worker
        if not _WORKER.fullmatch(worker):
            return False
        hold = self._hold_path(worker)
        if not hold.exists():
            return False
        probe = sqlite3.connect(hold, isolation_level=None, timeout=0)
        try:
            probe.execute("BEGIN EXCLUSIVE")
        except sqlite3.OperationalError:
            return True  # its owner still holds it
        finally:
            probe.close()
        with contextlib.suppress(OSError):
            hold.unlink()  # left behind by a worker that died
        return False

    def held_elsewhere(self, action: Action) -> bool:
        """True if another worker that is still running is carrying out this action."""
        if action.state not in UNFINISHED or action.owner == self.worker:
            return False
        return self.alive(action.owner)

    def claim(self, action: Action) -> Action | None:
        """Take over an unfinished action, as it was read, unless a running worker has it or
        it has changed since. Returns it as it now is, or None."""
        with self._tx() as conn:
            row = conn.execute(
                "SELECT state, owner FROM actions WHERE action_id = ?", (action.action_id,)
            ).fetchone()
            if row is None or row["state"] != action.state.value:
                return None
            if row["owner"] != self.worker:
                if self.alive(row["owner"]):
                    return None
                conn.execute(
                    "UPDATE actions SET owner = ? WHERE action_id = ?",
                    (self.worker, action.action_id),
                )
        return self.get(action.action_id)

    @contextmanager
    def _tx(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                yield self._conn
            except BaseException:
                self._conn.execute("ROLLBACK")
                raise
            self._conn.execute("COMMIT")

    def _rows(self, sql: str, *values: Any) -> list[sqlite3.Row]:
        with self._lock:
            return self._conn.execute(sql, values).fetchall()

    # ---- actions -------------------------------------------------------------------------

    def create(
        self,
        *,
        action_id: str,
        scope: str,
        tool: str,
        identity: str,
        occurrence: int,
        idem_key: str | None,
        args: dict[str, Any],
        session: str,
        turn: int,
        now: float,
        call_id: str | None = None,
    ) -> Action:
        """Insert a new action in state SENDING, committed before its first send. A call ID
        is committed with it, so a crash cannot keep one and lose the other."""
        with self._tx() as conn:
            conn.execute(
                "INSERT INTO actions (action_id, scope, tool, identity, occurrence, state, "
                "idem_key, args, attempts, first_sent_at, last_sent_at, session, turn, "
                "created_at, updated_at, owner) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?, ?, ?, ?, ?)",
                (
                    action_id,
                    scope,
                    tool,
                    identity,
                    occurrence,
                    State.SENDING.value,
                    idem_key,
                    json.dumps(record_args(args), sort_keys=True),
                    now,
                    now,
                    session,
                    turn,
                    now,
                    now,
                    self.worker,
                ),
            )
            if call_id is not None:
                _bind(conn, scope, call_id, action_id)
        return self.get(action_id)

    def bind_call_id(self, scope: str, call_id: str, action_id: str) -> None:
        """Say which action the call with this ID asked for."""
        with self._tx() as conn:
            _bind(conn, scope, call_id, action_id)

    def action_for_call_id(self, scope: str, call_id: str) -> Action | None:
        rows = self._rows(
            "SELECT actions.* FROM call_ids JOIN actions USING (action_id) "
            "WHERE call_ids.scope = ? AND call_ids.call_id = ?",
            scope,
            call_id,
        )
        return _row_to_action(rows[0]) if rows else None

    def get(self, action_id: str) -> Action:
        rows = self._rows("SELECT * FROM actions WHERE action_id = ?", action_id)
        if not rows:
            raise KeyError(action_id)
        return _row_to_action(rows[0])

    def find(self, scope: str, identity: str) -> list[Action]:
        rows = self._rows(
            "SELECT * FROM actions WHERE scope = ? AND identity = ? ORDER BY occurrence",
            scope,
            identity,
        )
        return [_row_to_action(row) for row in rows]

    def next_occurrence(self, scope: str, identity: str) -> int:
        """The occurrence a new action with this identity gets: after every one there was,
        including those that were pruned."""
        rows = self._rows(
            "SELECT MAX(n) AS last FROM ("
            "SELECT MAX(occurrence) AS n FROM actions WHERE scope = ? AND identity = ? "
            "UNION ALL SELECT occurrence FROM pruned WHERE key = ?)",
            scope,
            identity,
            _pruned_key(scope, identity),
        )
        return int(rows[0]["last"] or 0) + 1

    def prune(self, before: float, *, dry_run: bool = False) -> int:
        """Delete the actions that are done or failed and have not changed since `before`,
        with what was recorded about them; return how many. Actions that are unfinished or
        wait for a person are always kept. A deleted action is forgotten: a call that asks
        for it again counts as new, so `before` must be older than any retry can be."""
        old = "SELECT action_id FROM actions WHERE state IN (?, ?) AND updated_at < ?"
        marks = (State.DONE.value, State.FAILED.value, before)
        with self._tx() as conn:
            rows = conn.execute(
                "SELECT scope, identity, MAX(occurrence) AS last, COUNT(*) AS n FROM actions "
                "WHERE state IN (?, ?) AND updated_at < ? GROUP BY scope, identity",
                marks,
            ).fetchall()
            count = int(sum(row["n"] for row in rows))
            if dry_run or not count:
                return count
            conn.executemany(
                "INSERT INTO pruned (key, occurrence) VALUES (?, ?) ON CONFLICT (key) "
                "DO UPDATE SET occurrence = MAX(occurrence, excluded.occurrence)",
                [(_pruned_key(row["scope"], row["identity"]), row["last"]) for row in rows],
            )
            for table in ("shown", "calls", "call_ids"):
                conn.execute(f"DELETE FROM {table} WHERE action_id IN ({old})", marks)
            conn.execute(f"DELETE FROM actions WHERE action_id IN ({old})", marks)
        return count

    def all(self, scope: str) -> list[Action]:
        rows = self._rows(
            "SELECT * FROM actions WHERE scope = ? ORDER BY created_at, occurrence", scope
        )
        return [_row_to_action(row) for row in rows]

    def unfinished(self, scope: str) -> list[Action]:
        marks = ",".join("?" for _ in UNFINISHED)
        rows = self._rows(
            f"SELECT * FROM actions WHERE scope = ? AND state IN ({marks}) ORDER BY created_at",
            scope,
            *(state.value for state in UNFINISHED),
        )
        return [_row_to_action(row) for row in rows]

    def transition(
        self,
        action_id: str,
        new: State,
        *,
        now: float,
        detail: str | None = None,
        result: dict[str, Any] | None = None,
        sent: bool = False,
        expect: State | None = None,
    ) -> Action:
        """Move an action to a new state, checking the transition is allowed, and make this
        worker its owner.

        With sent=True the attempt counter and send times are updated too: this is the
        commit that happens before a request leaves. `expect` is the state the caller read:
        if the action has moved on since, or a running worker is carrying it out, it raises
        Busy and changes nothing.
        """
        with self._tx() as conn:
            row = conn.execute(
                "SELECT state, first_sent_at, owner FROM actions WHERE action_id = ?",
                (action_id,),
            ).fetchone()
            if row is None:
                raise KeyError(action_id)
            old = State(row["state"])
            if expect is not None and old != expect:
                raise Busy(action_id, f"it is {old.value} now, not {expect.value}")
            if old in UNFINISHED and row["owner"] != self.worker and self.alive(row["owner"]):
                raise Busy(action_id, "another worker is carrying it out")
            check_transition(old, new)
            sets = ["state = ?", "updated_at = ?", "owner = ?"]
            values: list[Any] = [new.value, now, self.worker]
            if detail is not None:
                sets.append("detail = ?")
                values.append(detail)
            if result is not None:
                sets.append("result = ?")
                # Only shown, never sent, so what cannot be kept exactly is kept as text.
                values.append(json.dumps(record(result, lenient=True), sort_keys=True))
            if sent:
                sets += ["attempts = attempts + 1", "last_sent_at = ?"]
                values.append(now)
                if row["first_sent_at"] is None:
                    sets.append("first_sent_at = ?")
                    values.append(now)
            values.append(action_id)
            conn.execute(f"UPDATE actions SET {', '.join(sets)} WHERE action_id = ?", values)
        return self.get(action_id)

    def resolve_by_person(self, action_id: str, happened: bool, *, now: float) -> Action:
        """Record a person's answer for an action that waits for one. Only for that: a
        program may be working on any other."""
        with self._tx() as conn:
            row = conn.execute(
                "SELECT state FROM actions WHERE action_id = ?", (action_id,)
            ).fetchone()
            if row is None:
                raise KeyError(action_id)
            if State(row["state"]) != State.ESCALATED:
                raise InvalidTransition(f"the action is {row['state']}, not waiting for a person")
            new = State.DONE if happened else State.FAILED
            conn.execute(
                "UPDATE actions SET state = ?, detail = ?, updated_at = ? WHERE action_id = ?",
                (new.value, "confirmed by a person", now, action_id),
            )
        return self.get(action_id)

    def open_actions(self) -> list[Action]:
        """Every action whose outcome is not known, in any scope, oldest first."""
        rows = self._rows(
            "SELECT * FROM actions WHERE state NOT IN (?, ?) ORDER BY created_at, occurrence",
            State.DONE.value,
            State.FAILED.value,
        )
        return [_row_to_action(row) for row in rows]

    # ---- what each session has been shown ------------------------------------------------

    def mark_shown(self, session: str, action_id: str, status: str, now: float) -> None:
        with self._tx() as conn:
            conn.execute(
                "INSERT INTO shown (session, action_id, status, at) VALUES (?, ?, ?, ?) "
                "ON CONFLICT (session, action_id) DO UPDATE SET status = excluded.status, "
                "at = excluded.at",
                (session, action_id, status, now),
            )

    def forget_shown(self, session: str, action_id: str) -> None:
        """Undo mark_shown: the answer never reached the session."""
        with self._tx() as conn:
            conn.execute(
                "DELETE FROM shown WHERE session = ? AND action_id = ?", (session, action_id)
            )

    def shown_status(self, session: str, action_id: str) -> str | None:
        rows = self._rows(
            "SELECT status FROM shown WHERE session = ? AND action_id = ?", session, action_id
        )
        return str(rows[0]["status"]) if rows else None

    def delivered_done(self, action_id: str) -> bool:
        """True if any session was shown this action as done."""
        rows = self._rows(
            "SELECT 1 FROM shown WHERE action_id = ? AND status = 'done' LIMIT 1", action_id
        )
        return bool(rows)

    def record_call(
        self,
        *,
        scope: str,
        session: str,
        turn: int,
        tool: str,
        action_id: str,
        decision: str,
        now: float,
    ) -> None:
        with self._tx() as conn:
            conn.execute(
                "INSERT INTO calls (scope, session, turn, tool, action_id, decision, at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (scope, session, turn, tool, action_id, decision, now),
            )
