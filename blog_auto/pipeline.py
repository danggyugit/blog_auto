"""하루 한 번 실행: 지난 예약 확인 -> 주제 선정 -> 작성·검증 -> 다음 날 예약."""
import re
from datetime import datetime, timedelta, timezone

import requests

from . import gates, render, research, topics, writer
from .config import KST
from .llm import BudgetExceeded, LLMError
from .publishers import PublishError, parse_time
from .schedule import pick_time

ATTEMPTS_PER_POST = 3


class Pipeline:
    def __init__(self, cfg, db, llm, publisher, now=None):
        self.cfg, self.db, self.llm, self.pub = cfg, db, llm, publisher
        self.now = now or datetime.now(KST)
        self.today = self.now.date()

    # ---- 발행 확인 ----
    def sync(self):
        """끊긴 발행을 정리하고, 예약 시각이 지난 글이 실제로 공개됐는지 확인한다."""
        for r in self.db.rows("SELECT * FROM posts WHERE state='DRAFTING'"):
            self.db.update(r["id"], state="FAILED", reason="작성 중 중단")
        for r in self.db.rows("SELECT * FROM posts WHERE state='PUBLISHING' AND publisher=?", self.cfg.publisher):
            try:
                rid = self.pub.find(r["topic_key"], r["title"])
            except PublishError as e:
                self.db.log("SYNC_ERROR", e, r["id"])
                continue
            if rid:
                self.db.update(r["id"], state="SCHEDULED", remote_id=rid)
            else:
                self.db.update(r["id"], state="FAILED", reason="발행 요청이 도달하지 않음")
        for r in self.db.rows("SELECT * FROM posts WHERE state='SCHEDULED' AND publisher=?", self.cfg.publisher):
            if parse_time(r["scheduled_at"]) > self.now:
                continue
            try:
                live, url = self.pub.status(r["remote_id"])
            except PublishError as e:
                self.db.log("SYNC_ERROR", e, r["id"])
                continue
            if live:
                self.db.update(r["id"], state="PUBLISHED", url=url)
            else:
                self.db.log("NOT_LIVE", "예약 시각이 지났지만 공개되지 않음", r["id"])

    # ---- 주제 ----
    def candidates(self):
        found = topics.seasonal(self.today) + topics.documents()
        for name, fn in (("benefit", lambda: topics.benefits(self.cfg)),
                         ("policy", lambda: topics.policies(self.llm, self.today))):
            try:
                found += fn()
            except BudgetExceeded:
                raise
            except (LLMError, RuntimeError, ValueError, requests.RequestException) as e:
                # requests 예외 문자열에는 인증키가 든 URL이 있을 수 있어 종류만 기록한다
                detail = type(e).__name__ if isinstance(e, requests.RequestException) else e
                self.db.log("SOURCE_ERROR", f"{name}: {detail}")
        since = (self.now - timedelta(days=30)).astimezone(timezone.utc).isoformat()
        recent = dict(self.db.rows(
            "SELECT category,COUNT(*) FROM posts WHERE state IN('SCHEDULED','PUBLISHED') AND created_at>=? "
            "GROUP BY category", since))
        return topics.rank(found, self.db.used_keys(), recent)

    # ---- 글 하나 ----
    def make_post(self, topic, when) -> bool:
        pid = self.db.start(topic)
        try:
            sources = topic.sources or research.find_sources(self.llm, topic, self.today)
            if not sources:
                return self._reject(pid, ["쓸 수 있는 공식 출처를 찾지 못함"])
            self.db.update(pid, sources=[{"url": s.url, "title": s.title} for s in sources])
            if topic.must_contain and not any(topic.must_contain in s.text for s in sources):
                return self._reject(pid, [f"출처에 {topic.must_contain}년 자료가 없음"])
            past = [r[0] for r in self.db.rows(
                "SELECT title FROM posts WHERE title IS NOT NULL AND state IN('SCHEDULED','PUBLISHED','PUBLISHING')")]
            draft, problems = None, []
            for _ in range(2):  # 처음 한 번, 고쳐 쓰기 한 번
                draft = writer.write(self.llm, topic, sources, self.today, draft, problems)
                if not draft.enough_information:
                    return self._reject(pid, ["공식 자료 부족"])
                problems = gates.check(draft, sources, topic, past)
                if not problems:
                    problems = writer.check(self.llm, draft, sources, self.today)
                if not problems:
                    break
            self.db.update(pid, title=draft.title, draft=draft.model_dump())
            if problems:
                return self._reject(pid, problems)
            image = self.cfg.var / "images" / f"{topic.key}.png"
            image.parent.mkdir(exist_ok=True)
            render.thumbnail(draft.title, topic.category, self.cfg.font, image)
            body = render.html(draft, sources, self.today)
        except LLMError as e:
            self.db.update(pid, state="FAILED", reason=str(e))
            return False
        # 여기부터는 외부에 글이 생길 수 있으므로 먼저 상태를 남긴다
        self.db.update(pid, state="PUBLISHING", scheduled_at=when.isoformat(), publisher=self.cfg.publisher)
        tags = [t for t in (re.sub(r"[#,\s]+", "", t) for t in draft.tags) if t][:8]
        try:
            rid = self.pub.schedule(topic.key, draft.title, body, draft.description, tags, image, when)
        except PublishError as e:
            # 요청이 실제로 처리됐는지는 다음 sync가 확인한다
            self.db.log("PUBLISH_ERROR", e, pid)
            raise
        self.db.update(pid, state="SCHEDULED", remote_id=rid)
        return True

    def _reject(self, pid, problems):
        self.db.update(pid, state="REJECTED", reason=" / ".join(problems))
        return False

    # ---- 전체 ----
    def run(self) -> str:
        self.sync()
        if self.db.get("paused") == "1":
            return "일시정지 상태라 새 글을 만들지 않았습니다."
        day = self.today + timedelta(days=1)
        taken = [t for t in (parse_time(r[0]) for r in self.db.rows(
            "SELECT scheduled_at FROM posts WHERE state IN('PUBLISHING','SCHEDULED','PUBLISHED')")) if t.date() == day]
        done, tried, note = 0, 0, ""
        need = self.cfg.posts_per_day - len(taken)
        try:
            queue = self.candidates() if need > 0 else []
            for topic in queue:
                if done >= need or tried >= need * ATTEMPTS_PER_POST:
                    break
                when = pick_time(day, self.cfg.start_hour, self.cfg.end_hour, taken, self.cfg.min_gap)
                if not when:
                    note = " 빈 발행 시간대가 없습니다."
                    break
                tried += 1
                if self.make_post(topic, when):
                    done += 1
                    taken.append(when)
        except BudgetExceeded as e:
            for r in self.db.rows("SELECT id FROM posts WHERE state='DRAFTING'"):
                self.db.update(r["id"], state="FAILED", reason=str(e))
            note = f" {e}: 생성을 멈췄습니다."
        except PublishError as e:
            note = f" 발행 오류로 중단: {e}"
        msg = f"{day} 예약 {len(taken)}건(이번에 {done}건, 시도 {tried}건). 이달 비용 ${self.db.month_cost():.2f}.{note}"
        self.db.log("RUN", msg)
        return msg
