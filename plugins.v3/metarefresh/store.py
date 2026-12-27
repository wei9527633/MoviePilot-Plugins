"""Private, durable work ledger. Only this plugin writes the database."""

import json
import sqlite3
import threading
import time
from weakref import finalize
from contextlib import contextmanager

ACTIVE = ("queued", "sending", "verify", "uncertain")
BUSY = "state IN ('queued','sending','verify','uncertain')"
COLUMNS = (
    "id",
    "server",
    "lib",
    "library",
    "item",
    "label",
    "kind",
    "gaps",
    "state",
    "mode",
    "reason",
    "due",
    "tries",
    "priority",
    "stamp",
    "scope",
    "batch",
    "revision",
    "signature",
)


class Ledger:
    def __init__(self, path):
        self.mutex = threading.RLock()
        self.db = sqlite3.connect(str(path), timeout=8, check_same_thread=False)
        self._close = finalize(self, self.db.close)
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS work(
              id TEXT PRIMARY KEY, server TEXT, lib TEXT, library TEXT, item TEXT,
              label TEXT, kind TEXT, gaps TEXT, state TEXT, mode TEXT, reason TEXT,
              due REAL, tries INTEGER, priority INTEGER, stamp REAL, scope TEXT, batch TEXT,
              revision TEXT, signature TEXT);
            CREATE INDEX IF NOT EXISTS ready ON work(state,due);
            CREATE TABLE IF NOT EXISTS backoff(id TEXT PRIMARY KEY,n INTEGER,stamp REAL);
            CREATE TABLE IF NOT EXISTS episode_posts(id TEXT PRIMARY KEY,stamp REAL);
            CREATE TABLE IF NOT EXISTS events(id TEXT PRIMARY KEY, payload TEXT, due REAL, tries INTEGER);
            CREATE TABLE IF NOT EXISTS props(key TEXT PRIMARY KEY,value TEXT);
        """)
        # An interrupted POST may have reached the server. Only read it back.
        with self.tx() as db:
            db.execute("UPDATE work SET state='uncertain',reason='中断后待复核' WHERE state='sending'")

    @contextmanager
    def tx(self):
        with self.mutex, self.db:
            yield self.db

    def get(self, key, default=None):
        with self.tx() as db:
            row = db.execute("SELECT value FROM props WHERE key=?", (key,)).fetchone()
            return json.loads(row[0]) if row else default

    def set(self, key, value):
        with self.tx() as db:
            db.execute("INSERT OR REPLACE INTO props VALUES (?,?)", (key, json.dumps(value)))

    def put(self, rows, resolved=()):
        with self.tx() as db:
            db.executemany(
                "UPDATE work SET state='complete',reason='再次检查已完整',gaps='',stamp=? "
                "WHERE id=? AND state NOT IN ('queued','sending','verify','uncertain','complete')",
                ((time.time(), uid) for uid in resolved),
            )
            db.executemany(
                "INSERT INTO work VALUES ("
                + ",".join("?" for _ in COLUMNS)
                + ") ON CONFLICT(id) DO UPDATE SET "
                + ",".join(f"{c}=excluded.{c}" for c in COLUMNS[1:])
                + " WHERE NOT "
                + BUSY,
                (tuple(r[k] for k in COLUMNS) for r in rows),
            )
            db.execute("DELETE FROM backoff WHERE stamp<?", (time.time() - 90 * 86400,))
            db.execute("DELETE FROM work WHERE stamp<? AND NOT " + BUSY, (time.time() - 90 * 86400,))

    def update(self, key, old, state, reason="", **extra):
        extra.update(state=state, reason=reason, stamp=time.time())
        with self.tx() as db:
            return db.execute(
                "UPDATE work SET " + ",".join(k + "=?" for k in extra) + " WHERE id=? AND state=?",
                (*extra.values(), key, old),
            ).rowcount

    def remaining(self, batch):
        with self.tx() as db:
            return db.execute(
                "SELECT count(*) FROM work WHERE batch=? AND state='queued'", (batch,)
            ).fetchone()[0]

    def follow_up_ids(self, scope, limit):
        with self.tx() as db:
            return [
                r[0]
                for r in db.execute(
                    "SELECT item FROM work WHERE scope=? AND state IN ('missing','review') "
                    "AND mode='emby_episode' AND kind='Episode' AND gaps='简介' "
                    "AND stamp>? ORDER BY stamp LIMIT ?",
                    (scope, time.time() - 90 * 86400, limit),
                )
            ]

    def recent_episodes(self):
        with self.tx() as db:
            return {
                r[0] for r in db.execute("SELECT id FROM episode_posts WHERE stamp>?", (time.time() - 86400,))
            }

    def mark_episode(self, uid):
        with self.tx() as db:
            now = time.time()
            db.execute("DELETE FROM episode_posts WHERE stamp<=?", (now - 86400,))
            db.execute("INSERT OR REPLACE INTO episode_posts VALUES (?,?)", (uid, now))

    def pending_checks(self):
        with self.tx() as db:
            return {
                r["id"]: dict(r)
                for r in db.execute("SELECT * FROM work WHERE state IN ('verify','uncertain')")
            }

    def ready(self, verify=False, batch=None):
        clause = "state IN ('verify','uncertain')" if verify else "state='queued'"
        with self.tx() as db:
            args = [time.time()]
            if batch:
                clause += " AND batch=?"
                args.insert(0, batch)
            row = db.execute(
                "SELECT * FROM work WHERE " + clause + " AND due<=? ORDER BY priority, due LIMIT 1", args
            ).fetchone()
            return dict(row) if row else None

    def reschedule(self, key, success):
        """Remember unresolved attempts for adaptive cooldown on later automatic scans."""
        with self.tx() as db:
            if success:
                db.execute("DELETE FROM backoff WHERE id=?", (key,))
            else:
                db.execute(
                    "INSERT INTO backoff VALUES (?,1,?) ON CONFLICT(id) DO UPDATE SET "
                    "n=min(n+1,4), stamp=excluded.stamp",
                    (key, time.time()),
                )

    def backoff(self):
        with self.tx() as db:
            return dict(db.execute("SELECT id,n FROM backoff WHERE stamp>?", (time.time() - 90 * 86400,)))

    def counts(self):
        with self.tx() as db:
            stats = dict(db.execute("SELECT state,count(*) FROM work GROUP BY state"))
            stats["events"] = db.execute("SELECT count(*) FROM events").fetchone()[0]
            stats["titles"] = db.execute("SELECT count(*) FROM work WHERE gaps LIKE '%占位标题%'").fetchone()[
                0
            ]
            return stats

    def control(self, action):
        with self.tx() as db:
            if action == "cancel":
                db.execute("UPDATE work SET state='cancelled', reason='用户取消' WHERE state='queued'")
                db.execute("DELETE FROM events")
            if action != "cancel":
                db.execute(
                    "INSERT OR REPLACE INTO props VALUES ('paused',?)", (json.dumps(action == "pause"),)
                )

    def event(self, key, payload, delay):
        with self.tx() as db:
            db.execute(
                "INSERT OR IGNORE INTO events VALUES (?,?,?,0)",
                (key, json.dumps(payload), time.time() + delay),
            )

    def due_events(self):
        with self.tx() as db:
            return list(db.execute("SELECT * FROM events WHERE due<=? ORDER BY due LIMIT 30", (time.time(),)))

    def finish_event(self, event, retry):
        with self.tx() as db:
            if retry and event["tries"] < 2:
                db.execute(
                    "UPDATE events SET tries=tries+1,due=? WHERE id=?",
                    (time.time() + 60 * (event["tries"] + 1), event["id"]),
                )
            else:
                db.execute("DELETE FROM events WHERE id=?", (event["id"],))

    def page(self, group, query, lib, page):
        condition = {
            "active": BUSY,
            "complete": "state='complete'",
            "failed": "state='failed'",
            "protected": "state='protected'",
            "titles": "gaps LIKE '%占位标题%'",
            "all": "1",
        }.get(group, "state!='complete' AND NOT " + BUSY)
        where = " WHERE " + condition + " AND instr(lower(label),lower(?))>0 AND (?='' OR scope=?)"
        args = (query[:100], lib, lib)
        with self.tx() as db:
            total = db.execute("SELECT count(*) FROM work" + where, args).fetchone()[0]
            page = min(max(1, page), max(1, (total + 11) // 12))
            rows = db.execute(
                "SELECT id,label,kind,library,server,gaps,state,mode,reason,due,stamp,revision "
                "FROM work" + where + " ORDER BY stamp DESC,id LIMIT 12 OFFSET ?",
                (*args, (page - 1) * 12),
            )
            return dict(total=total, page=page, rows=[dict(r) for r in rows])

    def selected(self, ids):
        with self.tx() as db:
            return [
                dict(r)
                for r in db.execute(
                    "SELECT * FROM work WHERE id IN (" + ",".join("?" for _ in ids) + ") ORDER BY id", ids
                )
            ]

    def enqueue(self, rows, mode):
        with self.tx() as db:
            for r in rows:
                changed = db.execute(
                    "UPDATE work SET state='queued',mode=?,tries=0,priority=1,due=0,"
                    "reason='已确认',batch='manual' WHERE id=? AND revision=? AND NOT " + BUSY,
                    (mode, r["id"], r["revision"]),
                ).rowcount
                if not changed:
                    raise ValueError("清单已变化，请重新预览")
