"""Ticket and outbox operations. Each state transition is transactional."""
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
import json
import sqlite3
import time

from werkzeug.security import generate_password_hash


REVIEWERS = {"ops", "supervisor"}
STATUSES = ("New", "Pending review", "Manual reply needed", "Approved", "Sent", "Delivery uncertain", "Rejected", "Closed")
SCHEMA = """
CREATE TABLE IF NOT EXISTS users(
 id INTEGER PRIMARY KEY, username TEXT NOT NULL UNIQUE, email TEXT NOT NULL,
 role TEXT NOT NULL CHECK(role IN ('ops','supervisor','admin')),
 password TEXT NOT NULL, active INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS links(chat TEXT PRIMARY KEY, party TEXT NOT NULL, updated INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS tickets(
 id INTEGER PRIMARY KEY, source TEXT NOT NULL, event TEXT NOT NULL, chat TEXT NOT NULL,
 created INTEGER NOT NULL, status TEXT NOT NULL, intent TEXT NOT NULL DEFAULT '',
 job TEXT, boxes TEXT NOT NULL DEFAULT '[]', owner TEXT, reason TEXT NOT NULL DEFAULT '',
 draft TEXT NOT NULL DEFAULT '', final TEXT NOT NULL DEFAULT '', citations TEXT NOT NULL DEFAULT '[]',
 reviewer INTEGER REFERENCES users(id), drafted INTEGER, approved INTEGER, approver INTEGER REFERENCES users(id),
 version INTEGER NOT NULL DEFAULT 1, UNIQUE(source,event)
);
CREATE INDEX IF NOT EXISTS review_queue ON tickets(reviewer,status,drafted);
CREATE TABLE IF NOT EXISTS audits(
 id INTEGER PRIMARY KEY, stamp INTEGER NOT NULL, user INTEGER REFERENCES users(id),
 ticket INTEGER REFERENCES tickets(id) ON DELETE CASCADE, action TEXT NOT NULL,
 changed INTEGER NOT NULL DEFAULT 0, before_text TEXT, after_text TEXT
);
CREATE TABLE IF NOT EXISTS outbox(
 id INTEGER PRIMARY KEY, ticket INTEGER NOT NULL REFERENCES tickets(id) ON DELETE CASCADE,
 kind TEXT NOT NULL, state TEXT NOT NULL DEFAULT 'queued', attempted INTEGER, provider_id TEXT,
 UNIQUE(ticket,kind)
);
CREATE TABLE IF NOT EXISTS offsets(source TEXT PRIMARY KEY, last_id INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS documents(
 code TEXT PRIMARY KEY, version INTEGER NOT NULL, file TEXT NOT NULL, root TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS limits(bucket TEXT PRIMARY KEY, count INTEGER NOT NULL, expires INTEGER NOT NULL);
"""


def now():
    return int(time.time())


def time_label(value):
    return datetime.fromtimestamp(value, timezone.utc).strftime("%d %b %Y %H:%M UTC") if value else "—"


def record(db, actor, ticket, action, before=None, after=None):
    db.execute("INSERT INTO audits(stamp,user,ticket,action,changed,before_text,after_text) VALUES(?,?,?,?,?,?,?)",
               (now(), actor, ticket, action, int(before != after), before, after))


class Store:
    def __init__(self, location):
        self.path = Path(location)
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        with self.connect(write=True) as db:
            db.executescript(SCHEMA)
        self.path.chmod(0o600)

    @contextmanager
    def connect(self, write=False):
        db = sqlite3.connect(self.path, timeout=8, isolation_level=None)
        db.row_factory = sqlite3.Row
        try:
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("PRAGMA busy_timeout=8000")
            db.execute("PRAGMA journal_mode=WAL")
            if write:
                db.execute("BEGIN IMMEDIATE")
            yield db
            if write:
                db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    def rate(self, subject, limit, period=60):
        current = now()
        bucket = f"{subject}:{current // period}"
        with self.connect(write=True) as db:
            db.execute("DELETE FROM limits WHERE expires <= ?", (current,))
            db.execute("""INSERT INTO limits VALUES(?,1,?) ON CONFLICT(bucket)
                          DO UPDATE SET count=count+1""", (bucket, current + period * 2))
            return db.execute("SELECT count FROM limits WHERE bucket=?", (bucket,)).fetchone()[0] <= limit

    def add_user(self, username, email, role, password, actor=None):
        with self.connect(write=True) as db:
            cursor = db.execute("INSERT INTO users(username,email,role,password) VALUES(?,?,?,?)",
                                (username.casefold(), email, role, generate_password_hash(password)))
            record(db, actor, None, "create_user")
            return cursor.lastrowid

    def set_role(self, user_id, role, active, actor):
        with self.connect(write=True) as db:
            row = db.execute("SELECT role,active FROM users WHERE id=?", (user_id,)).fetchone()
            if not row or user_id == actor:
                raise ValueError("Use a different administrator to change this account.")
            if (row["role"] in REVIEWERS and row["active"] and (role == "admin" or not active)):
                db.execute("UPDATE tickets SET reviewer=NULL,version=version+1 WHERE reviewer=? "
                           "AND status IN ('New','Pending review','Manual reply needed')", (user_id,))
            db.execute("UPDATE users SET role=?,active=? WHERE id=?", (role, int(active), user_id))
            record(db, actor, None, "update_user_access")

    def users(self):
        with self.connect() as db:
            return db.execute("SELECT id,username,email,role,active FROM users ORDER BY username").fetchall()

    def user(self, identifier, lookup="id"):
        field = "username" if lookup == "username" else "id"
        with self.connect() as db:
            return db.execute(f"SELECT * FROM users WHERE {field}=? AND active=1", (identifier,)).fetchone()

    def seed_links(self, contacts):
        with self.connect(write=True) as db:
            db.executemany("INSERT OR IGNORE INTO links VALUES(?,?,?)",
                           ((chat, party, now()) for chat, party in contacts.items()))

    def link(self, chat, party, actor):
        with self.connect(write=True) as db:
            if db.execute("""SELECT 1 FROM outbox o JOIN tickets t ON t.id=o.ticket
                             WHERE o.kind='reply' AND o.state='attempting' AND t.chat=?""", (chat,)).fetchone():
                raise ValueError("A reply is in flight. Wait for its delivery state before changing this link.")
            db.execute("INSERT INTO links VALUES(?,?,?) ON CONFLICT(chat) "
                       "DO UPDATE SET party=excluded.party,updated=excluded.updated", (chat, party or "", now()))
            record(db, actor, None, "link_chat" if party else "unlink_chat")

    def offset(self, source):
        with self.connect() as db:
            row = db.execute("SELECT last_id FROM offsets WHERE source=?", (source,)).fetchone()
            return row[0] + 1 if row else None

    def ingest(self, source, event, chat, intent=None, job=None, boxes=None, reason="", skip=False):
        with self.connect(write=True) as db:
            if not skip:
                linked = db.execute("SELECT party FROM links WHERE chat=?", (chat,)).fetchone()
                owner = job["owner"] if job else None
                verified = bool(linked and owner and linked["party"] == owner)
                if not reason and not verified:
                    reason = "Shipment reference or sender could not be verified."
                reviewer = db.execute("""
                    SELECT u.id FROM users u LEFT JOIN tickets t ON t.reviewer=u.id
                    AND t.status IN ('New','Pending review','Manual reply needed')
                    WHERE u.active=1 AND u.role='ops' GROUP BY u.id ORDER BY count(t.id),u.id LIMIT 1
                """).fetchone()
                created = db.execute("""INSERT OR IGNORE INTO tickets
                    (source,event,chat,created,status,intent,job,boxes,owner,reason,reviewer)
                    VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
                    (source, str(event), chat, now(), "Manual reply needed" if reason else "New", intent or "",
                     job["id"] if verified else None, json.dumps(sorted(boxes or [])) if verified else "[]",
                     owner if verified else None, reason, reviewer[0] if reviewer else None))
                if created.rowcount:
                    record(db, None, created.lastrowid, "received")
            if source != "fixture":
                db.execute("INSERT INTO offsets VALUES(?,?) ON CONFLICT(source) DO UPDATE "
                           "SET last_id=max(last_id,excluded.last_id)", (source, int(event)))

    def queued(self):
        with self.connect() as db:
            return db.execute("SELECT * FROM tickets WHERE status='New' ORDER BY id LIMIT 10").fetchall()

    def save_draft(self, ticket, draft, citations, reason):
        with self.connect(write=True) as db:
            cursor = db.execute("""UPDATE tickets SET draft=?,citations=?,reason=?,drafted=?,status=?,version=version+1
                                 WHERE id=? AND status='New'""",
                                (draft, json.dumps(citations), reason, now() if draft else None,
                                 "Pending review" if draft else "Manual reply needed", ticket))
            if cursor.rowcount:
                record(db, None, ticket, "drafted" if draft else "manual")

    @staticmethod
    def scope(actor):
        if actor["role"] == "supervisor":
            return "1=1", []
        if actor["role"] == "ops":
            return "(t.reviewer=? OR t.reviewer IS NULL)", [actor["id"]]
        return "1=0", []

    def visible(self, actor, ticket=None):
        scope, args = self.scope(actor)
        condition = "AND t.id=?" if ticket is not None else ""
        if ticket is not None:
            args.append(ticket)
        with self.connect() as db:
            return db.execute(f"""SELECT t.*,u.username AS assigned,a.username AS approved_by
                                 FROM tickets t LEFT JOIN users u ON t.reviewer=u.id
                                 LEFT JOIN users a ON t.approver=a.id
                                 WHERE {scope} {condition} ORDER BY t.id DESC LIMIT 250""", args).fetchall()

    def review_counts(self, actor, reminder_seconds):
        scope, args = self.scope(actor)
        with self.connect() as db:
            return db.execute(f"""SELECT
                count(CASE WHEN status='Pending review' THEN 1 END) AS pending,
                count(CASE WHEN status='Pending review' AND drafted<? THEN 1 END) AS overdue,
                count(CASE WHEN status='Manual reply needed' THEN 1 END) AS manual
                FROM tickets t WHERE {scope}""", [now() - reminder_seconds, *args]).fetchone()

    def history(self, ticket):
        with self.connect() as db:
            return db.execute("""SELECT a.*,u.username FROM audits a LEFT JOIN users u ON u.id=a.user
                               WHERE ticket=? ORDER BY a.id""", (ticket,)).fetchall()

    @staticmethod
    def authorized(db, ticket):
        return bool(ticket["owner"] and db.execute("SELECT 1 FROM links WHERE chat=? AND party=?",
                                                   (ticket["chat"], ticket["owner"])).fetchone())

    def action(self, actor, ticket_id, version, action, text="", reviewer=None):
        if actor["role"] not in REVIEWERS:
            raise PermissionError()
        with self.connect(write=True) as db:
            ticket = db.execute("SELECT * FROM tickets WHERE id=?", (ticket_id,)).fetchone()
            if not ticket or (actor["role"] == "ops" and ticket["reviewer"] not in (None, actor["id"])):
                raise PermissionError()
            if version != ticket["version"]:
                raise ValueError("The ticket changed. Reload it before taking action.")
            status = ticket["status"]
            if action == "approve" and status in ("Pending review", "Manual reply needed"):
                if not self.authorized(db, ticket):
                    raise ValueError("The owning customer link must be verified before sending.")
                db.execute("""UPDATE tickets SET status='Approved',final=?,approver=?,approved=?,
                            reviewer=coalesce(reviewer,?),version=version+1 WHERE id=?""",
                           (text, actor["id"], now(), actor["id"], ticket_id))
                db.execute("INSERT INTO outbox(ticket,kind) VALUES(?,'reply')", (ticket_id,))
                record(db, actor["id"], ticket_id, "approved", ticket["draft"], text)
            elif action == "reject" and status in ("New", "Pending review", "Manual reply needed"):
                db.execute("UPDATE tickets SET status='Rejected',version=version+1 WHERE id=?", (ticket_id,))
                record(db, actor["id"], ticket_id, "rejected")
            elif action == "close" and status in ("Rejected", "Sent", "Manual reply needed", "Delivery uncertain"):
                db.execute("UPDATE tickets SET status='Closed',version=version+1 WHERE id=?", (ticket_id,))
                record(db, actor["id"], ticket_id, "closed")
            elif action == "assign" and actor["role"] == "supervisor" and status in ("New", "Pending review", "Manual reply needed"):
                if reviewer and not db.execute("SELECT 1 FROM users WHERE id=? AND active=1 AND role IN ('ops','supervisor')",
                                               (reviewer,)).fetchone():
                    raise ValueError("Choose an active reviewer.")
                db.execute("UPDATE tickets SET reviewer=?,version=version+1 WHERE id=?", (reviewer, ticket_id))
                record(db, actor["id"], ticket_id, "reassigned")
            else:
                raise ValueError("That action is unavailable in this ticket state.")

    def schedule_reminders(self, seconds):
        with self.connect(write=True) as db:
            db.execute("""INSERT OR IGNORE INTO outbox(ticket,kind)
                          SELECT id,'reminder' FROM tickets WHERE status='Pending review' AND drafted<?""",
                       (now() - seconds,))

    def claim(self, kind):
        with self.connect(write=True) as db:
            task = db.execute("""SELECT t.*,o.id AS outbox_id FROM outbox o JOIN tickets t ON o.ticket=t.id
                                 WHERE o.state='queued' AND o.kind=? ORDER BY o.id LIMIT 1""", (kind,)).fetchone()
            if not task:
                return None
            state = "attempting"
            if kind == "reply" and (task["status"] != "Approved" or not self.authorized(db, task)):
                state = "blocked"
                db.execute("UPDATE tickets SET status='Delivery uncertain',version=version+1 WHERE id=?", (task["id"],))
                record(db, None, task["id"], "delivery_blocked_link")
            if kind == "reminder" and task["status"] != "Pending review":
                state = "cancelled"
            db.execute("UPDATE outbox SET state=?,attempted=? WHERE id=?", (state, now(), task["outbox_id"]))
            return task if state == "attempting" else None

    def finish(self, task, kind, state, provider_id=None):
        with self.connect(write=True) as db:
            db.execute("UPDATE outbox SET state=?,provider_id=? WHERE id=? AND state='attempting'",
                       (state, provider_id, task["outbox_id"]))
            if kind == "reply":
                db.execute("UPDATE tickets SET status=?,version=version+1 WHERE id=? AND status='Approved'",
                           ("Sent" if state == "sent" else "Delivery uncertain", task["id"]))
            record(db, None, task["id"], f"{kind}_{state}")

    def recover(self):
        with self.connect(write=True) as db:
            for task in db.execute("SELECT ticket,kind FROM outbox WHERE state='attempting'").fetchall():
                if task["kind"] == "reply":
                    db.execute("UPDATE tickets SET status='Delivery uncertain',version=version+1 WHERE id=? "
                               "AND status='Approved'", (task["ticket"],))
                record(db, None, task["ticket"], f"{task['kind']}_uncertain_after_restart")
            db.execute("UPDATE outbox SET state='uncertain' WHERE state='attempting'")

    def retention(self, ticket_days, audit_days):
        with self.connect(write=True) as db:
            db.execute("DELETE FROM tickets WHERE status IN ('Closed','Sent','Rejected') AND created<?",
                       (now() - ticket_days * 86400,))
            db.execute("DELETE FROM audits WHERE stamp<?", (now() - audit_days * 86400,))

    def overrides(self):
        with self.connect() as db:
            return {row["code"]: dict(row) for row in db.execute("SELECT * FROM documents")}

    def activate(self, code, version, file, root, actor):
        with self.connect(write=True) as db:
            previous = db.execute("SELECT version FROM documents WHERE code=?", (code,)).fetchone()
            if previous and version <= previous[0]:
                raise ValueError("This procedure version has already been replaced.")
            db.execute("""INSERT INTO documents VALUES(?,?,?,?) ON CONFLICT(code) DO UPDATE
                          SET version=excluded.version,file=excluded.file,root=excluded.root""",
                       (code, version, file, str(root)))
            record(db, actor, None, "procedure_activated")
