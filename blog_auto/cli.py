"""글은 Claude가 쓰고 크롬으로 올린다. 이 명령들은 주제 선정, 근거 저장, 검문, 중복 방지를 맡는다."""
import argparse
import json
import sys
from datetime import datetime, timedelta, timezone

from pydantic import ValidationError

from . import gates, render, research, topics
from .config import KST, Config, load_env
from .db import DB
from .models import Draft
from .schedule import pick_time

MAX_TRIES = 2  # 처음 한 번, 고쳐 쓰기 한 번


class Stop(Exception):
    """사용자에게 이유를 보여주고 끝낸다."""


class App:
    def __init__(self, cfg, db, now=None):
        self.cfg, self.db = cfg, db
        self.now = now or datetime.now(KST)
        self.today = self.now.date()
        self.day = self.today + timedelta(days=1)

    def _times(self):
        return [datetime.fromisoformat(r[0]) for r in self.db.rows(
            "SELECT scheduled_at FROM posts WHERE state IN('PUBLISHING','SCHEDULED','PUBLISHED')")]

    def _planned(self):
        return [t for t in self._times() if t.date() == self.day]

    def _topics(self):
        return topics.seasonal(self.today) + topics.documents()

    def next(self):
        """오늘 할 일. 끝나지 않은 발행 확인이 새 글보다 먼저다."""
        brief = lambda r: {"key": r["topic_key"], "title": r["title"], "scheduled_at": r["scheduled_at"]}
        due = [brief(r) for r in self.db.rows("SELECT * FROM posts WHERE state='SCHEDULED'")
               if datetime.fromisoformat(r["scheduled_at"]) <= self.now]
        stuck = [brief(r) for r in self.db.rows("SELECT * FROM posts WHERE state='PUBLISHING'")]
        since = (self.now - timedelta(days=30)).astimezone(timezone.utc).isoformat()
        recent = dict(self.db.rows(
            "SELECT category,COUNT(*) FROM posts WHERE state IN('SCHEDULED','PUBLISHED') AND created_at>=? "
            "GROUP BY category", since))
        used = self.db.used_keys() - {r[0] for r in self.db.rows("SELECT topic_key FROM posts WHERE state='DRAFTING'")}
        paused = self.db.get("paused") == "1"
        return {
            "today": str(self.today), "blog_id": self.cfg.blog_id, "paused": paused,
            "check_if_exists_on_blog": stuck, "check_if_public": due,
            "posts_to_write": 0 if paused or stuck else max(0, self.cfg.posts_per_day - len(self._planned())),
            "category_counts_30d": {c: recent.get(c, 0) for c in topics.SHARE}, "category_target": topics.SHARE,
            "topics": [{"key": t.key, "title": t.title, "brief": t.brief}
                       for t in topics.rank(self._topics(), used, recent)[:8]]}

    def fetch(self, url):
        if not research.is_official(url):
            raise Stop("공식 기관 주소가 아닙니다. config.OFFICIAL_DOMAINS에 있는 기관만 근거로 씁니다.")
        src = research.fetch(url)
        if not src:
            raise Stop("본문을 받을 수 없습니다(접속 실패, 본문 없음, 목록 페이지). 다른 공식 페이지를 쓰세요.")
        research.save(self.cfg.var, src, self.today)
        return src

    def submit(self, data):
        """검문을 통과하면 발행용 묶음을 만들고 PUBLISHING으로 바꾼다."""
        if self.db.get("paused") == "1":
            raise Stop("일시정지 상태입니다.")
        if self.db.rows("SELECT 1 FROM posts WHERE state='PUBLISHING'"):
            raise Stop("발행이 끝나지 않은 글이 있습니다. next로 확인하고 done 또는 fail로 먼저 정리하세요.")
        taken = self._times()
        if len(self._planned()) >= self.cfg.posts_per_day:
            raise Stop(f"{self.day} 발행량을 이미 채웠습니다.")
        sources = []
        for url in data["sources"]:
            src = research.load(self.cfg.var, url, self.today)
            if not src:
                raise Stop(f"오늘 fetch로 받지 않은 출처입니다: {url}")
            sources.append(src)
        if not sources:
            raise Stop("출처가 없습니다.")
        t = data["topic"]
        if "key" in t:
            topic = next((x for x in self._topics() if x.key == t["key"]), None)
            if not topic:
                raise Stop(f"없는 주제입니다: {t['key']}")
        else:
            topic = topics.found(t["category"], t["title"], sources[0].url, self.today, t.get("published", ""), sources[0])
        row = self.db.post(topic.key)
        if row and row["state"] not in ("DRAFTING", "FAILED"):
            raise Stop(f"이미 다룬 주제입니다({row['state']}).")
        draft = Draft.model_validate(data["draft"])
        when = pick_time(self.day, self.cfg.start_hour, self.cfg.end_hour, taken, self.cfg.min_gap)
        if not when:
            raise Stop("빈 발행 시간대가 없습니다.")
        pid = row["id"] if row and row["state"] == "DRAFTING" else self.db.start(topic)
        tries = self.db.post(topic.key)["tries"] + 1
        self.db.update(pid, title=draft.title, draft=draft.model_dump(), tries=tries,
                       sources=[{"url": s.url, "title": s.title} for s in sources])
        past = [r[0] for r in self.db.rows("SELECT title FROM posts WHERE state IN('SCHEDULED','PUBLISHED')")]
        problems = gates.check(draft, sources, topic, past)
        if problems:
            final = tries >= MAX_TRIES
            if final:
                self.db.update(pid, state="REJECTED", reason=" / ".join(problems))
            return {"ok": False, "problems": problems,
                    "next": "폐기됨. 다음 주제로 넘어가세요." if final else "고쳐서 한 번만 다시 submit 하세요."}
        out = self.cfg.var / "posts" / topic.key
        out.mkdir(parents=True, exist_ok=True)
        thumb = None
        if self.cfg.font:
            thumb = str(render.thumbnail(draft.title, topic.category, self.cfg.font, out / "thumb.png"))
        (out / "body.html").write_text(
            '<!doctype html><html lang="ko"><meta charset="utf-8"><title>본문</title><body>'
            + render.html(draft, sources, self.today) + "</body></html>", encoding="utf-8")
        # 블로그에 글이 생기기 전에 상태를 남긴다. 중간에 끊겨도 다음 실행이 먼저 확인한다.
        self.db.update(pid, state="PUBLISHING", scheduled_at=when.isoformat())
        return {"ok": True, "key": topic.key, "title": draft.title, "schedule_at": f"{when:%Y-%m-%d %H:%M}",
                "tags": [x for x in (x.lstrip("#").replace(" ", "") for x in draft.tags) if x][:10],
                "category": render.LABELS[topic.category], "folder": str(out), "thumbnail": thumb}

    def move(self, key, state, url="", reason=""):
        allowed = {"SCHEDULED": ("PUBLISHING",), "PUBLISHED": ("PUBLISHING", "SCHEDULED"),
                   "FAILED": ("DRAFTING", "PUBLISHING", "SCHEDULED")}
        row = self.db.post(key)
        if not row or row["state"] not in allowed[state]:
            raise Stop(f"{key}: {row['state'] if row else '없는 글'} 상태에서 {state}로 바꿀 수 없습니다.")
        if state == "PUBLISHED" and not url.startswith("https://"):
            raise Stop("공개된 글의 주소가 필요합니다.")
        self.db.update(row["id"], state=state, **({"url": url} if url else {}), reason=reason)


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8")
    p = argparse.ArgumentParser(prog="blog_auto")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("next", help="오늘 할 일과 추천 주제")
    sub.add_parser("fetch", help="공식 페이지 본문을 받아 근거로 저장").add_argument("url")
    sub.add_parser("submit", help="초안 검문, 통과하면 발행용 묶음 생성").add_argument("file")
    sub.add_parser("scheduled", help="네이버 예약 목록에서 확인한 글").add_argument("key")
    c = sub.add_parser("published", help="공개를 확인한 글")
    c.add_argument("key")
    c.add_argument("url")
    c = sub.add_parser("fail", help="블로그에 글이 없음을 확인한 실패")
    c.add_argument("key")
    c.add_argument("reason")
    for name, text in (("status", "최근 글"), ("pause", "새 글 중지"), ("resume", "새 글 재개")):
        sub.add_parser(name, help=text)
    a = p.parse_args(argv)
    load_env()
    cfg = Config()
    db = DB(cfg.var / "blog.db")
    app = App(cfg, db)
    show = lambda x: print(json.dumps(x, ensure_ascii=False, indent=1))
    try:
        if a.cmd == "next":
            show(app.next())
        elif a.cmd == "fetch":
            s = app.fetch(a.url)
            print(f"URL: {s.url}\n제목: {s.title}\n\n{s.text}")
        elif a.cmd == "submit":
            with open(a.file, encoding="utf-8") as f:
                result = app.submit(json.load(f))
            show(result)
            return 0 if result["ok"] else 1
        elif a.cmd == "scheduled":
            app.move(a.key, "SCHEDULED")
        elif a.cmd == "published":
            app.move(a.key, "PUBLISHED", a.url)
        elif a.cmd == "fail":
            app.move(a.key, "FAILED", reason=a.reason)
        elif a.cmd == "status":
            for r in db.rows("SELECT * FROM posts ORDER BY id DESC LIMIT 20"):
                print(f"{r['state']:<10} {(r['scheduled_at'] or '-')[:16]:<16} {r['title'] or r['topic']}  "
                      f"{r['url'] or r['reason'] or ''}")
        else:
            db.set("paused", "1" if a.cmd == "pause" else "0")
    except (Stop, ValidationError, ValueError, KeyError) as e:
        print(f"중단: {type(e).__name__ + ' ' if isinstance(e, KeyError) else ''}{e}", file=sys.stderr)
        return 2
    return 0
