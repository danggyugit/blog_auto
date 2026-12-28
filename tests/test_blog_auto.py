from datetime import date, datetime, timedelta

import pytest

from blog_auto import gates, render, research, topics
from blog_auto.cli import App, Stop
from blog_auto.config import KST, Config
from blog_auto.db import DB
from blog_auto.models import Draft, Fact, Faq, Section, Source, Topic
from blog_auto.schedule import pick_time

URL = "https://www.wetax.go.kr/guide"
TEXT = ("2027년 자동차세 연납 신청 기간은 2027. 1. 16. ~ 1. 31. 입니다. 1월에 신청하면 연세액의 5%를 공제합니다. "
        "위택스에서 로그인한 뒤 신청할 수 있습니다. 수수료는 1,000원입니다. ") * 5
NOW = datetime(2027, 1, 5, 6, 0, tzinfo=KST)


def draft(**kw):
    para = "자동차세를 미리 내면 세금을 덜 낼 수 있습니다. 해당되는지 먼저 확인해 보세요. " * 7
    base = dict(
        title="2027년 자동차세 연납 신청 기간과 공제율 정리", description="연납 안내",
        summary=["1월 31일까지 신청", "5% 공제"],
        sections=[Section(heading=h, paragraphs=[para], bullets=[], table=[]) for h in ("대상", "기간", "방법")],
        faqs=[Faq(question="수수료가 있나요?", answer="1,000원입니다.")], tags=["자동차세", "#연납"],
        facts=[Fact(statement="s", quote=q, source_url=URL) for q in
               ("1월에 신청하면 연세액의 5%를 공제합니다", "위택스에서 로그인한 뒤", "수수료는 1,000원입니다")])
    return Draft(**{**base, **kw})


SRC = [Source(URL, "위택스", TEXT)]
KEY = "seasonal-car-tax-prepay-2027"
TOPIC = Topic(KEY, "seasonal", "자동차세 연납", must_contain="2027")


@pytest.fixture
def cfg(tmp_path, monkeypatch):
    for k in ("BLOG_ID", "BLOG_POSTS_PER_DAY", "BLOG_HOURS"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("BLOG_VAR", str(tmp_path))
    return Config()


@pytest.fixture
def db(cfg):
    return DB(cfg.var / "t.db")


# ---- 검문 ----
def test_gate_passes_good_draft():
    assert gates.check(draft(), SRC, TOPIC) == []


@pytest.mark.parametrize("change,expect", [
    ({"summary": ["7% 공제"]}, "출처에 없는 숫자: 7%"),
    ({"summary": ["2월 3일까지"]}, "출처에 없는 숫자"),
    ({"facts": [Fact(statement="s", quote="누구나 무료로 신청할 수 있습니다", source_url=URL)] * 3}, "출처에 없는 인용"),
    ({"facts": [Fact(statement="s", quote="위택스에서 로그인한 뒤", source_url="https://evil.example")] * 3}, "출처에 없는 인용"),
    ({"facts": []}, "3개 미만"),
    ({"summary": ["자세히 https://x.kr"]}, "URL"),
    ({"summary": ["제가 직접 해봤어요"]}, "금지 표현"),
])
def test_gate_blocks(change, expect):
    assert any(expect in p for p in gates.check(draft(**change), SRC, TOPIC))


def test_gate_blocks_old_year_and_duplicate_title():
    old = [Source(URL, "t", TEXT.replace("2027", "2026"))]
    assert any("2027년 자료가 없음" in p for p in gates.check(draft(), old, TOPIC))
    assert any("유사" in p for p in gates.check(draft(), SRC, TOPIC, [draft().title + "!"]))


def test_number_forms():
    assert gates.numbers("2027.3.1.") == {"2027년", "3월", "1일"}
    assert gates.numbers("2027-03-01") == {"2027년", "3월", "1일"}
    assert gates.numbers("9.1. ~ 9.15.") == {"9월", "1일", "15일"}
    assert gates.numbers("1~3월, 1,000 원, 2.50%") == {"1월", "3월", "1000원", "2.5%"}


# ---- 출처 ----
@pytest.mark.parametrize("url,ok", [
    ("https://www.nts.go.kr/a", True), ("https://nts.go.kr", True), ("https://fakents.go.kr.evil.com", False),
    ("https://evilnts.go.kr", False), ("ftp://nts.go.kr", False), ("https://nts.go.kr@evil.com/", False)])
def test_is_official(url, ok):
    assert research.is_official(url) is ok


def _response(body, url=URL, status=200, ctype="text/html"):
    class R:
        status_code, headers = status, {"content-type": ctype}
        def __enter__(self): return self
        def __exit__(self, *a): pass
        def iter_content(self, n): yield body
    R.url = url
    return R()


def test_fetch(monkeypatch):
    page = f"<title>안내</title><nav>메뉴</nav><script>x</script><main>{TEXT}</main>".encode()
    cases = [(_response(page), True), (_response(page, url="https://evil.com"), False),
             (_response(b"<p>short</p>"), False), (_response(page, status=404), False),
             (_response(page, ctype="application/pdf"), False)]
    for resp, ok in cases:
        monkeypatch.setattr(research.requests, "get", lambda *a, _r=resp, **k: _r)
        got = research.fetch(URL)
        assert bool(got) is ok
        if ok:
            assert "메뉴" not in got.text and got.title == "안내"


def test_fetch_retries_dropped_connection(monkeypatch):
    seq = [research.requests.ConnectionError(), _response(f"<main>{TEXT}</main>".encode())]

    def get(*a, **k):
        r = seq.pop(0)
        if isinstance(r, Exception):
            raise r
        return r
    monkeypatch.setattr(research.requests, "get", get)
    monkeypatch.setattr(research.time, "sleep", lambda s: None)
    assert research.fetch(URL)


def test_page_furniture_dates_do_not_prove_freshness():
    page = "2026.01.10 발표\n오늘 2027.01.05\n2027년 1월 5일\nCopyright 2027 기관\n2027.01.15 마감"
    got = research.drop_page_dates(page, date(2027, 1, 5))
    assert "2027.01.05" not in got and "1월 5일" not in got and "Copyright" not in got
    assert "2026.01.10" in got and "2027.01.15" in got


# ---- 주제 ----
def test_calendar_every_entry_appears_once_a_year():
    seen, d = {}, date(2027, 1, 1)
    while d < date(2028, 1, 1):
        for t in topics.seasonal(d):
            seen.setdefault(t.key, d)
        d += timedelta(days=1)
    names = {k.rsplit("-", 1)[0] for k in seen}
    assert len(names) == len(topics._load("calendar.yaml"))
    assert any(t.key == "seasonal-policy-changes-2027" for t in topics.seasonal(date(2026, 12, 28)))


def test_rank_skips_used_and_puts_deadline_first():
    ts = topics.seasonal(date(2027, 1, 20)) + topics.documents()
    r = topics.rank(ts, {"document-resident-register"}, {"seasonal": 10})
    assert r[0].category == "seasonal"
    assert all(t.key != "document-resident-register" for t in r)


def test_policy_needs_recent_date_on_page():
    src, day = Source(URL, "t", "발표 2027.01.04"), date(2027, 1, 5)
    assert topics.found("policy", "가", URL, day, "2027-01-04", src).key.startswith("policy-")
    for published in ("2027-01-03", "2026-01-04", "", "2027-01-06"):
        with pytest.raises(ValueError):
            topics.found("policy", "가", URL, day, published, src)
    with pytest.raises(ValueError):
        topics.found("news", "가", URL, day)


# ---- 예약 ----
def test_pick_time_window_and_gap():
    day, taken = date(2027, 1, 6), []
    for _ in range(4):
        t = pick_time(day, 7, 22, taken, 120)
        assert 7 <= t.hour < 22 and all(abs((t - x).total_seconds()) >= 7200 for x in taken)
        taken.append(t)
    assert pick_time(day, 7, 8, [datetime(2027, 1, 6, 7, 30, tzinfo=KST)], 120) is None


# ---- 전체 흐름 ----
def app(cfg, db, days=0):
    a = App(cfg, db, NOW + timedelta(days=days))
    research.save(cfg.var, SRC[0], a.today)
    return a


def data(key=KEY, d=None, sources=(URL,)):
    return {"topic": {"key": key}, "sources": list(sources), "draft": (d or draft()).model_dump()}


def test_submit_schedule_publish(cfg, db):
    a = app(cfg, db)
    assert a.next()["posts_to_write"] == 1 and KEY in [t["key"] for t in a.next()["topics"]]
    r = a.submit(data())
    assert r["ok"] and r["schedule_at"].startswith("2027-01-06") and r["tags"] == ["자동차세", "연납"]
    body = (cfg.var / "posts" / KEY / "body.html").read_text(encoding="utf-8")
    assert URL in body and "AI가 작성" in body
    # 끊긴 채 다시 시작하면 새 글보다 확인이 먼저다
    n = a.next()
    assert [x["key"] for x in n["check_if_exists_on_blog"]] == [KEY] and n["posts_to_write"] == 0
    with pytest.raises(Stop):
        a.submit(data("document-resident-register"))
    a.move(KEY, "SCHEDULED")
    assert a.next()["posts_to_write"] == 0 and KEY not in [t["key"] for t in a.next()["topics"]]
    with pytest.raises(Stop, match="채웠습니다"):
        a.submit(data("document-resident-register"))
    later = app(cfg, db, 2)
    assert [x["key"] for x in later.next()["check_if_public"]] == [KEY]
    with pytest.raises(Stop):
        later.move(KEY, "PUBLISHED", "")
    later.move(KEY, "PUBLISHED", "https://blog.naver.com/x/1")
    with pytest.raises(Stop, match="이미 다룬"):
        later.submit(data())


def test_second_failure_discards_topic(cfg, db):
    a, bad = app(cfg, db), draft(summary=["99% 공제"])
    assert "한 번만" in a.submit(data(d=bad))["next"]
    assert KEY in [t["key"] for t in a.next()["topics"]]
    assert "폐기" in a.submit(data(d=bad))["next"]
    assert db.post(KEY)["state"] == "REJECTED"
    with pytest.raises(Stop):
        a.submit(data())
    assert not (cfg.var / "posts").exists()


def test_failed_post_can_be_retried_but_not_published_one(cfg, db):
    a = app(cfg, db)
    a.submit(data())
    a.move(KEY, "FAILED", reason="창이 닫힘")
    assert a.submit(data())["ok"]
    a.move(KEY, "PUBLISHED", "https://blog.naver.com/x/1")
    with pytest.raises(Stop):
        a.move(KEY, "FAILED")


def test_sources_must_be_fetched_today_and_official(cfg, db):
    a = app(cfg, db)
    with pytest.raises(Stop, match="fetch"):
        a.submit(data(sources=["https://www.nts.go.kr/none"]))
    with pytest.raises(Stop):
        App(cfg, db, NOW + timedelta(days=1)).submit(data())
    with pytest.raises(Stop, match="공식"):
        a.fetch("https://blog.example.com")


def test_pause_and_unknown_topic(cfg, db):
    a = app(cfg, db)
    with pytest.raises(Stop, match="없는 주제"):
        a.submit(data("nope"))
    db.set("paused", 1)
    assert a.next()["posts_to_write"] == 0
    with pytest.raises(Stop, match="일시정지"):
        a.submit(data())


def test_render_escapes():
    out = render.html(draft(summary=["<script>alert(1)</script>"]), SRC, NOW.date())
    assert "<script>" not in out
