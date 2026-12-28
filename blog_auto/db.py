"""SQLite 저장소. topic_key의 UNIQUE 제약이 중복 발행을 막는 마지막 방어선이다."""
import json
import sqlite3
from datetime import datetime, timezone

SCHEMA = """
CREATE TABLE IF NOT EXISTS posts(
  id INTEGER PRIMARY KEY, topic_key TEXT UNIQUE NOT NULL, category TEXT NOT NULL,
  topic TEXT NOT NULL, state TEXT NOT NULL, title TEXT, draft TEXT, sources TEXT,
  reason TEXT, scheduled_at TEXT, remote_id TEXT, url TEXT, publisher TEXT,
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS events(
  id INTEGER PRIMARY KEY, at TEXT NOT NULL, post_id INTEGER, kind TEXT NOT NULL, detail TEXT);
CREATE TABLE IF NOT EXISTS usage(
  id INTEGER PRIMARY KEY, at TEXT NOT NULL, step TEXT, tokens_in INTEGER, tokens_out INTEGER, usd REAL);
CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""
# DRAFTING -> PUBLISHING -> SCHEDULED -> PUBLISHED, 중간 탈락은 REJECTED(품질) / FAILED(기술 오류)
STATES = ("DRAFTING", "REJECTED", "PUBLISHING", "SCHEDULED", "PUBLISHED", "FAILED")


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class DB:
    def __init__(self, path):
        self.con = sqlite3.connect(path, timeout=30)
        self.con.row_factory = sqlite3.Row
        self.con.executescript(SCHEMA)

    def rows(self, sql, *args):
        return self.con.execute(sql, args).fetchall()

    def used_keys(self) -> set:
        """다시 쓰지 않을 주제. FAILED는 기술 오류라서 재시도할 수 있다."""
        return {r[0] for r in self.rows("SELECT topic_key FROM posts WHERE state!='FAILED'")}

    def start(self, topic) -> int:
        with self.con:
            self.con.execute("DELETE FROM posts WHERE topic_key=? AND state='FAILED'", (topic.key,))
            cur = self.con.execute(
                "INSERT INTO posts(topic_key,category,topic,state,created_at,updated_at) VALUES(?,?,?,?,?,?)",
                (topic.key, topic.category, topic.title, "DRAFTING", now(), now()))
        return cur.lastrowid

    def update(self, post_id, **values):
        if values.get("state") not in (None, *STATES):
            raise ValueError(values["state"])
        for k in ("draft", "sources"):
            if k in values and not isinstance(values[k], str):
                values[k] = json.dumps(values[k], ensure_ascii=False)
        cols = ",".join(f"{k}=?" for k in values)
        with self.con:
            self.con.execute(f"UPDATE posts SET {cols},updated_at=? WHERE id=?",
                             (*values.values(), now(), post_id))
        if "state" in values:
            self.log(values["state"], values.get("reason", ""), post_id)

    def log(self, kind, detail="", post_id=None):
        with self.con:
            self.con.execute("INSERT INTO events(at,post_id,kind,detail) VALUES(?,?,?,?)",
                             (now(), post_id, kind, str(detail)))

    def add_usage(self, step, tin, tout, usd):
        with self.con:
            self.con.execute("INSERT INTO usage(at,step,tokens_in,tokens_out,usd) VALUES(?,?,?,?,?)",
                             (now(), step, tin, tout, usd))

    def month_cost(self) -> float:
        return self.rows("SELECT COALESCE(SUM(usd),0) FROM usage WHERE at LIKE ?", now()[:7] + "%")[0][0]

    def get(self, key, default=""):
        r = self.rows("SELECT value FROM settings WHERE key=?", key)
        return r[0][0] if r else default

    def set(self, key, value):
        with self.con:
            self.con.execute("INSERT OR REPLACE INTO settings VALUES(?,?)", (key, str(value)))
