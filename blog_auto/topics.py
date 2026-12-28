"""주제 발굴. 공식 자료만으로 끝까지 자동 검증할 수 있는 네 종류만 다룬다."""
import hashlib
from datetime import date, timedelta

import yaml

from .config import ROOT
from .models import Source, Topic

# 최근 30일 발행 비중 목표
SHARE = {"seasonal": .35, "document": .25, "benefit": .25, "policy": .15}


def _load(name):
    return yaml.safe_load((ROOT / "data" / name).read_text(encoding="utf-8"))


def _day(year, md):
    return date(year, *map(int, md.split("-")))


def seasonal(today: date) -> list[Topic]:
    out = []
    for e in _load("calendar.yaml"):
        for year in (today.year, today.year + 1):
            start, end = _day(year, e["start"]), _day(year, e["end"])
            if not start - timedelta(days=e.get("lead", 14)) <= today <= end - timedelta(days=2):
                continue
            left = (end - today).days
            out.append(Topic(
                f"seasonal-{e['key']}-{year}", "seasonal", f"{year}년 {e['topic']}",
                e["brief"], 100 - min(left, 60) + e.get("demand", 3) * 5, str(year)))
    return out


def documents() -> list[Topic]:
    return [Topic(
        f"document-{e['key']}", "document", f"{e['name']} 발급 방법",
        f"발급 기관: {e['issuer']}. 용도, 공식 사이트, 온라인·모바일·방문 발급 가능 여부, 본인확인 수단, 수수료, "
        "주의사항. 로그인 이후 화면의 버튼 위치나 메뉴 순서는 출처 본문에 적힌 경우에만 다룬다.",
        e.get("demand", 3) * 5) for e in _load("documents.yaml")]


def found(category: str, title: str, url: str, today: date, published: str = "", source: Source | None = None) -> Topic:
    """Claude가 공식 페이지에서 직접 찾은 혜택·정책 주제. 정책은 최근 7일 발표분만 받는다."""
    if category == "policy":
        try:
            d = date.fromisoformat(published)
        except ValueError:
            raise ValueError("정책 글은 published에 발표일(YYYY-MM-DD)이 필요합니다") from None
        if not 0 <= (today - d).days <= 7:
            raise ValueError("발표한 지 7일이 지난 정책입니다")
        forms = (f"{d:%Y.%m.%d}", f"{d:%Y-%m-%d}", f"{d.year}년 {d.month}월 {d.day}일", f"{d.year}. {d.month}. {d.day}")
        if not source or not any(f in source.text for f in forms):
            raise ValueError("발표일을 출처 본문에서 확인할 수 없습니다")
    elif category != "benefit":
        raise ValueError("직접 찾은 주제의 분류는 benefit 또는 policy여야 합니다")
    return Topic(f"{category}-{hashlib.sha256(url.encode()).hexdigest()[:16]}", category, title)


def rank(topics, used: set, recent: dict) -> list[Topic]:
    """마감이 가까운 시즌 글이 먼저, 그다음은 비중이 모자란 분류 순."""
    total = sum(recent.values()) or 1

    def score(t):
        urgent = 1000 if t.category == "seasonal" and t.priority >= 95 else 0
        return urgent + (SHARE[t.category] - recent.get(t.category, 0) / total) * 200 + t.priority * .5

    return sorted((t for t in topics if t.key not in used), key=score, reverse=True)
