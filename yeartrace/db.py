"""SQLite storage. One connection per request or worker, bounded transactions."""

import contextlib
import json
import os
import sqlite3
import time
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS evidence(
 id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT NOT NULL, stamp TEXT NOT NULL,
 source TEXT NOT NULL, locator TEXT NOT NULL, signature TEXT NOT NULL,
 chat TEXT NOT NULL DEFAULT '', sender TEXT NOT NULL DEFAULT '', recipient TEXT NOT NULL DEFAULT '',
 project TEXT NOT NULL DEFAULT '', title TEXT NOT NULL, body TEXT NOT NULL DEFAULT '',
 subtype TEXT NOT NULL DEFAULT '', attachment TEXT NOT NULL DEFAULT '', sha TEXT NOT NULL DEFAULT '',
 warning TEXT NOT NULL DEFAULT '', meta TEXT NOT NULL DEFAULT '{}', transcript TEXT NOT NULL DEFAULT '',
 engine TEXT NOT NULL DEFAULT '', media_note TEXT NOT NULL DEFAULT '',
 active INTEGER NOT NULL DEFAULT 1, UNIQUE(source,locator,signature));
CREATE UNIQUE INDEX IF NOT EXISTS active_source ON evidence(source,locator) WHERE active=1;
CREATE INDEX IF NOT EXISTS at_date ON evidence(active,stamp);
CREATE INDEX IF NOT EXISTS at_digest ON evidence(sha,active,kind);
CREATE INDEX IF NOT EXISTS at_message ON evidence(chat,json_extract(meta,'$.message_id'));
CREATE INDEX IF NOT EXISTS at_reply ON evidence(chat,json_extract(meta,'$.reply_to'));
CREATE INDEX IF NOT EXISTS at_chat ON evidence(chat,stamp);
CREATE INDEX IF NOT EXISTS at_file ON evidence(title COLLATE NOCASE);
CREATE INDEX IF NOT EXISTS at_attachment ON evidence(attachment COLLATE NOCASE);
CREATE INDEX IF NOT EXISTS at_version ON evidence(json_extract(meta,'$.family'));
CREATE TABLE IF NOT EXISTS facts(
 id INTEGER PRIMARY KEY AUTOINCREMENT, date TEXT NOT NULL, title TEXT NOT NULL,
 project TEXT NOT NULL, people TEXT NOT NULL, outcome TEXT NOT NULL, detail TEXT NOT NULL,
 category TEXT NOT NULL, uncertainty TEXT NOT NULL, origin TEXT NOT NULL,
 merged_into INTEGER REFERENCES facts, revision INTEGER NOT NULL DEFAULT 1, created INTEGER NOT NULL);
CREATE INDEX IF NOT EXISTS facts_date ON facts(date,uncertainty);
CREATE TABLE IF NOT EXISTS proofs(
 fact INTEGER NOT NULL REFERENCES facts ON DELETE CASCADE, evidence INTEGER NOT NULL REFERENCES evidence,
 PRIMARY KEY(fact,evidence));
CREATE INDEX IF NOT EXISTS proof_source ON proofs(evidence);
CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS grants(kind TEXT NOT NULL, item INTEGER NOT NULL,
 version TEXT NOT NULL, seen INTEGER NOT NULL DEFAULT 0, PRIMARY KEY(kind,item));
CREATE TABLE IF NOT EXISTS jobs(
 id INTEGER PRIMARY KEY AUTOINCREMENT,module TEXT NOT NULL,provider TEXT NOT NULL,state TEXT NOT NULL,
 config TEXT NOT NULL,created INTEGER NOT NULL,updated INTEGER NOT NULL,elapsed REAL NOT NULL DEFAULT 0,
 note TEXT NOT NULL DEFAULT '',cap INTEGER NOT NULL DEFAULT 0,reserved INTEGER NOT NULL DEFAULT 0,
 cursor INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS tasks(
 id INTEGER PRIMARY KEY AUTOINCREMENT, job INTEGER NOT NULL REFERENCES jobs ON DELETE CASCADE,
 label TEXT NOT NULL, ref INTEGER, state TEXT NOT NULL, message TEXT NOT NULL DEFAULT '',
 bytes INTEGER NOT NULL DEFAULT 0, price TEXT NOT NULL DEFAULT '0', cost INTEGER NOT NULL DEFAULT 0, seconds REAL NOT NULL DEFAULT 0, unit INTEGER NOT NULL DEFAULT 0,
 elapsed REAL NOT NULL DEFAULT 0, charged INTEGER NOT NULL DEFAULT 0, UNIQUE(job,label,ref));
CREATE INDEX IF NOT EXISTS by_job ON tasks(job,state,id);
CREATE TABLE IF NOT EXISTS cache(
 sha TEXT NOT NULL, fingerprint TEXT NOT NULL, result TEXT NOT NULL, PRIMARY KEY(sha,fingerprint));
PRAGMA user_version=3;
"""
SEARCH = " || char(10) || ".join(
    "new." + c
    for c in ["title", "body", "transcript", "chat", "sender", "recipient", "project", "attachment"]
)
FTS = f"""
CREATE VIRTUAL TABLE IF NOT EXISTS words USING fts5(content,tokenize='trigram',detail=none);
CREATE TRIGGER IF NOT EXISTS insert_words AFTER INSERT ON evidence BEGIN
 INSERT INTO words(rowid,content) VALUES(new.id,{SEARCH}); END;
CREATE TRIGGER IF NOT EXISTS update_words AFTER UPDATE OF transcript,project ON evidence BEGIN
 DELETE FROM words WHERE rowid=old.id;
 INSERT INTO words(rowid,content) VALUES(new.id,{SEARCH}); END;
CREATE TRIGGER IF NOT EXISTS delete_words AFTER DELETE ON evidence BEGIN
 DELETE FROM words WHERE rowid=old.id; END;
"""


def default_home():
    if os.environ.get("YEARTRACE_HOME"):
        return Path(os.environ["YEARTRACE_HOME"]).expanduser().absolute()
    if os.name == "nt":
        return Path(os.environ["LOCALAPPDATA"]) / "YearTrace" / "data"
    return Path.home() / ".local" / "share" / "yeartrace"


def now():
    return int(time.time())


def dump(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def get(c, key, default=None):
    row = c.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    return json.loads(row[0]) if row else default


def put(c, key, value):
    c.execute("INSERT OR REPLACE INTO settings VALUES(?,?)", (key, dump(value)))


@contextlib.contextmanager
def connect(home):
    home = Path(home)
    home.mkdir(parents=True, exist_ok=True, mode=0o700)
    c = sqlite3.connect(home / "yeartrace.sqlite3", timeout=15)
    c.row_factory = sqlite3.Row
    try:
        c.execute("PRAGMA foreign_keys=ON")
        c.execute("PRAGMA secure_delete=ON")
        c.execute("PRAGMA cache_size=-8192")
        version = c.execute("PRAGMA user_version").fetchone()[0]
        if version == 1:
            c.execute("BEGIN IMMEDIATE")
            c.execute(
                "CREATE UNIQUE INDEX IF NOT EXISTS active_source ON evidence(source,locator) WHERE active=1"
            )
            fields = {r[1] for r in c.execute("PRAGMA table_info(tasks)")}
            if "bytes" not in fields:
                c.execute("ALTER TABLE tasks ADD COLUMN bytes INTEGER NOT NULL DEFAULT 0")
            if "price" not in fields:
                c.execute("ALTER TABLE tasks ADD COLUMN price TEXT NOT NULL DEFAULT '0'")
            c.execute("PRAGMA user_version=2")
            c.commit()
        if version in (1, 2):
            c.execute("BEGIN IMMEDIATE")
            c.execute("CREATE INDEX IF NOT EXISTS at_digest ON evidence(sha,active,kind)")
            c.execute(
                "CREATE INDEX IF NOT EXISTS at_message ON evidence(chat,json_extract(meta,'$.message_id'))"
            )
            c.execute(
                "CREATE INDEX IF NOT EXISTS at_reply ON evidence(chat,json_extract(meta,'$.reply_to'))"
            )
            c.execute("DROP INDEX IF EXISTS at_sha")
            c.execute("PRAGMA user_version=3")
            c.commit()
        if version > 3:
            raise ValueError("资料库由新版本创建，请升级程序后再打开")
        if not version:
            c.execute("PRAGMA journal_mode=WAL")
            c.executescript(SCHEMA)
            try:
                c.executescript(FTS)
            except sqlite3.OperationalError as e:
                if "tokenizer" not in str(e) and "no such module" not in str(e):
                    raise
        with c:
            yield c
    finally:
        c.close()


def has_fts(c):
    return bool(c.execute("SELECT 1 FROM sqlite_master WHERE name='words'").fetchone())


def purge(home):
    with connect(home) as c:
        c.execute("BEGIN IMMEDIATE")
        for table in ("grants", "proofs", "facts", "evidence", "jobs", "cache", "settings"):
            c.execute("DELETE FROM " + table)
        c.commit()
        c.execute("VACUUM")
        c.execute("PRAGMA wal_checkpoint(TRUNCATE)")


def save_evidence(c, row):
    """Keep older file revisions for citations, never silently move a citation."""
    key = (row["source"], row["locator"], row["signature"])
    prior = c.execute(
        "SELECT id,active,project FROM evidence WHERE source=? AND locator=? AND signature=?", key
    ).fetchone()
    if prior and prior["active"]:
        if row.get("project") and row["project"] != prior["project"]:
            c.execute("UPDATE evidence SET project=? WHERE id=?", (row["project"], prior["id"]))
            c.execute("UPDATE grants SET version='' WHERE kind='evidence' AND item=?", (prior["id"],))
        return prior["id"], False
    replaced = c.execute(
        "UPDATE evidence INDEXED BY active_source SET active=0 WHERE source=? AND locator=? AND active=1",
        key[:2],
    ).rowcount
    if replaced:
        # Returning to a previous file version later must not reactivate an old grant.
        c.execute(
            """UPDATE grants SET version='' WHERE kind='evidence' AND item IN
               (SELECT id FROM evidence WHERE source=? AND locator=?)""",
            key[:2],
        )
    if prior:
        c.execute(
            "UPDATE evidence SET active=1,project=? WHERE id=?",
            (row.get("project") or prior["project"], prior["id"]),
        )
        return prior["id"], False
    fields = ",".join(row)
    args = ",".join("?" for _ in row)
    ix = c.execute(f"INSERT INTO evidence({fields}) VALUES({args})", list(row.values())).lastrowid
    return ix, True
