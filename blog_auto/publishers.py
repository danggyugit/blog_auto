"""공식 API로만 발행한다. 예약은 플랫폼 기능을 쓰므로 상주 프로세스가 필요 없다.

공통 인터페이스
  schedule(key, title, html, description, tags, image, when) -> remote_id
  find(key, title) -> remote_id | None     발행 도중 끊긴 글을 찾는다
  status(remote_id) -> (공개 여부, URL)
"""
import html as html_lib
import os
from datetime import datetime, timezone

import requests

from .config import KST


class PublishError(RuntimeError):
    pass


def _need(*names):
    missing = [n for n in names if not os.environ.get(n)]
    if missing:
        raise SystemExit("환경변수가 비어 있습니다: " + ", ".join(missing))
    return [os.environ[n] for n in names]


class FilePublisher:
    """시험용. 글을 로컬 HTML로 저장한다."""

    def __init__(self, cfg):
        self.dir = cfg.var / "preview"
        self.dir.mkdir(exist_ok=True)

    def schedule(self, key, title, html, description, tags, image, when):
        t = html_lib.escape(title)
        (self.dir / f"{key}.html").write_text(
            f'<!doctype html><html lang="ko"><meta charset="utf-8"><title>{t}</title>'
            f'<body style="max-width:720px;margin:auto;padding:16px"><img src="{image.resolve().as_uri()}" '
            f'alt="{t}" style="width:100%"><h1>{t}</h1><p>예약: {when:%Y-%m-%d %H:%M}</p>{html}</body></html>',
            encoding="utf-8")
        return key

    def find(self, key, title):
        return key if (self.dir / f"{key}.html").exists() else None

    def status(self, remote_id):
        return True, (self.dir / f"{remote_id}.html").resolve().as_uri()


class _Http:
    def call(self, method, url, **kw):
        try:
            r = requests.request(method, url, timeout=60, **kw)
        except requests.RequestException as e:
            raise PublishError(f"연결 실패: {type(e).__name__}") from e
        if r.status_code >= 400:
            raise PublishError(f"{method} HTTP {r.status_code}: {r.text[:200]}")
        return r.json()


class WordPressPublisher(_Http):
    def __init__(self, cfg):
        url, user, password = _need("WP_URL", "WP_USER", "WP_APP_PASSWORD")
        if not url.startswith("https://"):
            raise SystemExit("WP_URL은 https:// 로 시작해야 합니다")
        self.api, self.auth = url.rstrip("/") + "/wp-json/wp/v2", (user, password)

    def _tag(self, name):
        for t in self.call("GET", f"{self.api}/tags", params={"search": name, "per_page": 100}, auth=self.auth):
            if html_lib.unescape(t["name"]).lower() == name.lower():
                return t["id"]
        return self.call("POST", f"{self.api}/tags", json={"name": name}, auth=self.auth)["id"]

    def schedule(self, key, title, html, description, tags, image, when):
        media = self.call("POST", f"{self.api}/media", auth=self.auth, data=image.read_bytes(), headers={
            "Content-Type": "image/png", "Content-Disposition": f'attachment; filename="{key}.png"'})
        self.call("POST", f"{self.api}/media/{media['id']}", auth=self.auth, json={"alt_text": title})
        post = self.call("POST", f"{self.api}/posts", auth=self.auth, json={
            "title": title, "content": html, "excerpt": description, "slug": key, "status": "future",
            "date_gmt": when.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S"),
            "featured_media": media["id"], "tags": [self._tag(t) for t in tags]})
        return str(post["id"])

    def find(self, key, title):
        found = self.call("GET", f"{self.api}/posts", auth=self.auth,
                          params={"slug": key, "status": "future,publish,draft,pending,private", "context": "edit"})
        return str(found[0]["id"]) if found else None

    def status(self, remote_id):
        p = self.call("GET", f"{self.api}/posts/{remote_id}", auth=self.auth, params={"context": "edit"})
        return p["status"] == "publish", p["link"]


class BloggerPublisher(_Http):
    """Blogger API v3. 이미지 업로드 API가 없어 썸네일은 붙지 않는다."""

    def __init__(self, cfg):
        blog, *self.oauth = _need("BLOGGER_BLOG_ID", "GOOGLE_CLIENT_ID", "GOOGLE_CLIENT_SECRET", "GOOGLE_REFRESH_TOKEN")
        self.api = f"https://www.googleapis.com/blogger/v3/blogs/{blog}/posts"
        self._headers = None

    @property
    def headers(self):
        if not self._headers:
            cid, secret, refresh = self.oauth
            token = self.call("POST", "https://oauth2.googleapis.com/token", data={
                "client_id": cid, "client_secret": secret, "refresh_token": refresh, "grant_type": "refresh_token"})
            self._headers = {"Authorization": "Bearer " + token["access_token"]}
        return self._headers

    def schedule(self, key, title, html, description, tags, image, when):
        # 초안으로 만든 뒤 예약한다. 두 호출 사이에 끊기면 공개되지 않은 초안만 남는다.
        p = self.call("POST", self.api, headers=self.headers, params={"isDraft": "true"},
                      json={"title": title, "content": html, "labels": tags})
        self.call("POST", f"{self.api}/{p['id']}/publish", headers=self.headers,
                  params={"publishDate": when.isoformat()})
        return p["id"]

    def find(self, key, title):
        for state in ("scheduled", "live", "draft"):
            res = self.call("GET", self.api, headers=self.headers, params={
                "status": state, "view": "ADMIN", "fetchBodies": "false", "maxResults": 50})
            for p in res.get("items", []):
                if p["title"] == title and state != "draft":
                    return p["id"]
        return None

    def status(self, remote_id):
        p = self.call("GET", f"{self.api}/{remote_id}", headers=self.headers, params={"view": "ADMIN"})
        return p.get("status") == "LIVE", p.get("url", "")


def make(cfg):
    kinds = {"file": FilePublisher, "wordpress": WordPressPublisher, "blogger": BloggerPublisher}
    if cfg.publisher == "naver":
        raise SystemExit("네이버 블로그는 공식 글쓰기 API가 없어 지원하지 않습니다. README의 '제외한 것'을 보세요.")
    if cfg.publisher not in kinds:
        raise SystemExit(f"알 수 없는 BLOG_PUBLISHER: {cfg.publisher}")
    return kinds[cfg.publisher](cfg)


def parse_time(s):
    return datetime.fromisoformat(s).astimezone(KST)
