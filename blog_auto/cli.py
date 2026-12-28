import argparse
import fcntl
import sys

import requests

from .config import Config, load_env
from .db import DB


def notify(cfg, text):
    if cfg.webhook:
        try:
            requests.post(cfg.webhook, json={"text": "[blog_auto] " + text}, timeout=10)
        except requests.RequestException:
            print("알림 전송 실패", file=sys.stderr)


def main(argv=None):
    p = argparse.ArgumentParser(prog="blog_auto")
    p.add_argument("command", choices=["run", "sync", "topics", "status", "pause", "resume"],
                   help="run: 하루치 전체 실행 / sync: 공개 여부 확인 / topics: 시즌·서류 주제 보기(무료) / "
                        "status: 최근 글 / pause·resume: 새 글 생성 중지·재개")
    args = p.parse_args(argv)
    load_env()
    cfg = Config()
    db = DB(cfg.var / "blog.db")

    if args.command in ("pause", "resume"):
        db.set("paused", "1" if args.command == "pause" else "0")
        print("일시정지" if args.command == "pause" else "재개")
    elif args.command == "status":
        for r in db.rows("SELECT * FROM posts ORDER BY id DESC LIMIT 20"):
            print(f"{r['state']:<10} {r['scheduled_at'] or '-':<26} {r['title'] or r['topic']}  {r['reason'] or ''}")
        print(f"이달 비용 ${db.month_cost():.2f} / ${cfg.monthly_budget:.0f}")
    elif args.command == "topics":
        from datetime import datetime

        from . import topics
        from .config import KST
        for t in topics.rank(topics.seasonal(datetime.now(KST).date()) + topics.documents(), db.used_keys(), {}):
            print(f"{t.category:<9} {t.title}")
    else:
        from .llm import LLM
        from .pipeline import Pipeline
        from .publishers import make
        with open(cfg.var / "run.lock", "w") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                sys.exit("다른 실행이 진행 중입니다.")
            pipe = Pipeline(cfg, db, LLM(cfg, db) if args.command == "run" else None, make(cfg))
            try:
                msg = pipe.run() if args.command == "run" else (pipe.sync() or "확인 완료")
            except Exception as e:
                db.log("CRASH", type(e).__name__)
                notify(cfg, f"실행 실패: {type(e).__name__}")
                raise
            print(msg)
            if args.command == "run":
                notify(cfg, msg)


if __name__ == "__main__":
    main()
