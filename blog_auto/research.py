"""공식 출처 본문 확보. 받은 본문은 저장해 두고 검문할 때 근거 대조에 쓴다."""
import hashlib
import io
import json
import re
import time
from datetime import datetime
from urllib.parse import urlparse

import requests
from bs4 import BeautifulSoup

from .config import KST, OFFICIAL_DOMAINS
from .models import Source

MAX_BYTES = 3_000_000
MAX_CHARS = 30_000
HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; blog-auto/1.0)"}


def is_official(url: str) -> bool:
    p = urlparse(url)
    host = (p.hostname or "").lower()
    return p.scheme in ("http", "https") and any(
        host == d or host.endswith("." + d) for d in OFFICIAL_DOMAINS)


def html_to_text(html) -> tuple[str, str]:
    soup = BeautifulSoup(html, "html.parser")
    title = soup.title.get_text(" ", strip=True) if soup.title else ""
    for tag in soup(["script", "style", "noscript", "nav", "header", "footer", "form"]):
        tag.decompose()
    main = soup.find("main") or soup.find(id="content") or soup.find("article") or soup
    lines = (" ".join(x.split()) for x in main.get_text("\n").splitlines())
    return title, "\n".join(x for x in lines if x)


def drop_page_dates(text: str, today) -> str:
    """페이지 틀에 찍히는 오늘 날짜와 저작권 연도를 지운다. 남겨 두면 지난 자료가 올해 자료로 통과한다."""
    text = re.sub(rf"{today.year}\s*[.\-/년]\s*0?{today.month}\s*[.\-/월]\s*0?{today.day}(?!\d)", "", text)
    return "\n".join(x for x in text.splitlines() if not re.search(r"copyright|ⓒ|©", x, re.I))


def fetch(url: str, tries=3) -> Source | None:
    """공식 페이지 본문. 쓸 수 없으면 None. 공공 사이트는 간헐적으로 끊겨서 연결 오류만 다시 시도한다."""
    for i in range(tries):
        try:
            return _fetch(url)
        except requests.RequestException:
            if i < tries - 1:
                time.sleep(2 * (i + 1))
    return None


def _fetch(url: str) -> Source | None:
    with requests.get(url, headers=HEADERS, timeout=15, stream=True) as r:
        # 리다이렉트로 공식 도메인을 벗어난 경우도 버린다
        if r.status_code != 200 or not is_official(r.url):
            return None
        if "html" not in r.headers.get("content-type", ""):
            return None
        body = io.BytesIO()
        for chunk in r.iter_content(65536):
            body.write(chunk)
            if body.tell() > MAX_BYTES:
                return None
    title, text = html_to_text(body.getvalue())
    text = drop_page_dates(text, datetime.now(KST).date())
    if len(text) < 300 or len(text) > MAX_CHARS:
        # 너무 짧으면 스크립트로 그리는 페이지, 너무 길면 목록일 가능성이 크다. 잘라 쓰지 않는다.
        return None
    return Source(url, title or url, text)


def _cache(folder, url, today):
    return folder / "sources" / f"{today}-{hashlib.sha256(url.encode()).hexdigest()[:16]}.json"


def save(folder, src: Source, today) -> None:
    path = _cache(folder, src.url, today)
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps(src.__dict__, ensure_ascii=False), encoding="utf-8")


def load(folder, url, today) -> Source | None:
    """오늘 fetch 명령으로 받은 본문만 근거로 인정한다."""
    path = _cache(folder, url, today)
    return Source(**json.loads(path.read_text(encoding="utf-8"))) if path.exists() else None
