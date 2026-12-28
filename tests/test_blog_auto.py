import json
from datetime import date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

from blog_auto import gates, publishers, render, research, topics, writer
from blog_auto.config import KST, Config
from blog_auto.db import DB
from blog_auto.llm import LLM, BudgetExceeded, LLMError
from blog_auto.models import Draft, Fact, Faq, FoundSources, PolicyItem, PolicyItems, Review, Section, Source, Topic
from blog_auto.pipeline import Pipeline
from blog_auto.schedule import pick_time

URL = "https://www.wetax.go.kr/guide"
TEXT = ("2027년 자동차세 연납 신청 기간은 2027. 1. 16. ~ 1. 31. 입니다. 1월에 신청하면 연세액의 5%를 공제합니다. "
        "위택스에서 로그인한 뒤 신청할 수 있습니다. 수수료는 1,000원입니다. ") * 5
NOW = datetime(2027, 1, 5, 6, 0, tzinfo=KST)


def draft(**kw):
    para = "자동차세를 미리 내면 세금을 덜 낼 수 있습니다. 해당되는지 먼저 확인해 보세요. " * 7
    base = dict(
        enough_information=True, title="2027년 자동차세 연납 신청 기간과 공제율 정리", description="연납 안내",
        summary=["1월 31일까지 신청", "5% 공제"],
        sections=[Section(heading=h, paragraphs=[para], bullets=[], table=[]) for h in ("대상", "기간", "방법")],
        faqs=[Faq(question="수수료가 있나요?", answer="1,000원입니다.")], tags=["자동차세", "#연납"],
        facts=[Fact(statement="s", quote=q, source_url=URL) for q in
               ("1월에 신청하면 연세액의 5%를 공제합니다", "위택스에서 로그인한 뒤", "수수료는 1,000원입니다")])
    return Draft(**{**base, **kw})


SRC = [Source(URL, "위택스", TEXT)]
TOPIC = Topic("seasonal-car-2027", "seasonal", "자동차세 연납", must_contain="2027", sources=SRC)


@pytest.fixture
def cfg(tmp_path, monkeypatch):
    for k in ("BLOG_PUBLISHER", "DATA_GO_KR_KEY", "BLOG_POSTS_PER_DAY"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("BLOG_VAR", str(tmp_path))
    monkeypatch.setenv("BLOG_MODEL", "test-model")
    c = Config()
    if not Path(c.font).exists():
        pytest.skip("BLOG_FONT 글꼴이 필요합니다")
    return c


@pytest.fixture
def db(cfg):
    return DB(cfg.var / "t.db")


class FakeLLM:
    def __init__(self, drafts=None, reviews=None):
        self.drafts, self.reviews, self.calls = drafts or [], reviews or [], []

    def ask(self, step, system, prompt, schema, *a):
        self.calls.append((step, prompt))
        if schema is Draft:
            return self.drafts.pop(0) if self.drafts else draft()
        if schema is Review:
            return self.reviews.pop(0) if self.reviews else Review(issues=[], publishable=True)
        if schema is PolicyItems:
            return PolicyItems(items=[])
        return FoundSources(sources=[])


# ---- 검문 ----
def test_gate_passes_good_draft():
    assert gates.check(draft(), SRC, TOPIC) == []


@pytest.mark.parametrize("change,expect", [
    ({"summary": ["7% 공제"]}, "출처에 없는 숫자: 7%"),
    ({"summary": ["2월 3일까지"]}, "출처에 없는 숫자"),
    ({"facts": [Fact(statement="s", quote="누구나 무료로 신청할 수 있습니다", source_url=URL)] * 3}, "출처에 없는 인용"),
    ({"facts": [Fact(statement="s", quote="위택스에서 로그인한 뒤", source_url="https://evil.example")] * 3}, "출처에 없는 인용"),
    ({"facts": []}, "3개 미만"),
    ({"enough_information": False}, "자료 부족"),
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


def test_benefits(cfg):
    assert topics.benefits(cfg) == []
    cfg.data_go_kr_key = "k"
    rows = [{"서비스ID": "A1", "서비스명": "가", "상세조회URL": "https://www.gov.kr/a", "소관기관유형": "중앙행정기관", "조회수": 5},
            {"서비스ID": "B1", "서비스명": "나", "상세조회URL": "https://www.gov.kr/b", "소관기관유형": "시군구", "조회수": 99}]
    got = topics.benefits(cfg, lambda *a, **k: NS(status_code=200, json=lambda: {"data": rows}))
    assert [t.key for t in got] == ["benefit-a1"] and "조회수: 5" in got[0].sources[0].text
    with pytest.raises(RuntimeError) as e:
        topics.benefits(cfg, lambda *a, **k: NS(status_code=401))
    assert "serviceKey" not in str(e.value)


def test_policy_date_must_be_on_page(monkeypatch):
    items = PolicyItems(items=[
        PolicyItem(title="가", url=URL + "1", published_date="2027-01-04", reader_benefit=""),
        PolicyItem(title="나", url=URL + "2", published_date="2027-01-03", reader_benefit=""),
        PolicyItem(title="다", url=URL + "3", published_date="2026-01-04", reader_benefit="")])
    monkeypatch.setattr(topics, "fetch", lambda u: Source(u, "t", "발표 2027.01.04"))
    got = topics.policies(NS(ask=lambda *a: items), date(2027, 1, 5))
    assert [t.title for t in got] == ["가"]


# ---- 예약 ----
def test_pick_time_window_and_gap():
    day, taken = date(2027, 1, 6), []
    for _ in range(4):
        t = pick_time(day, 7, 22, taken, 120)
        assert 7 <= t.hour < 22 and all(abs((t - x).total_seconds()) >= 7200 for x in taken)
        taken.append(t)
    assert pick_time(day, 7, 8, [datetime(2027, 1, 6, 7, 30, tzinfo=KST)], 120) is None


# ---- 전체 흐름 ----
def pipe(cfg, db, llm=None, pub=None, monkeypatch=None, queue=(TOPIC,), now=NOW):
    p = Pipeline(cfg, db, llm or FakeLLM(), pub or publishers.FilePublisher(cfg), now)
    p.candidates = lambda: [t for t in queue if t.key not in db.used_keys()]
    return p


def test_full_run_then_published_and_idempotent(cfg, db):
    assert "이번에 1건" in pipe(cfg, db).run()
    row = db.rows("SELECT * FROM posts")[0]
    assert row["state"] == "SCHEDULED" and row["scheduled_at"].startswith("2027-01-06")
    page = (cfg.var / "preview" / f"{TOPIC.key}.html").read_text(encoding="utf-8")
    assert URL in page and "AI가 작성" in page
    assert "이번에 0건" in pipe(cfg, db).run()  # 같은 날 다시 돌려도 늘지 않는다
    pipe(cfg, db, now=NOW + timedelta(days=2)).sync()
    assert db.rows("SELECT state FROM posts")[0][0] == "PUBLISHED"


def test_revise_once_then_reject_and_move_on(cfg, db):
    bad = draft(summary=["99% 공제"])
    llm = FakeLLM(drafts=[bad, bad, bad, draft()])
    second = Topic("document-x", "document", "x", sources=SRC)
    pipe(cfg, db, llm, queue=(TOPIC, second)).run()
    assert dict(db.rows("SELECT topic_key,state FROM posts")) == {TOPIC.key: "REJECTED", "document-x": "SCHEDULED"}
    assert "99%" in llm.calls[1][1]  # 고쳐 쓸 때 문제를 전달한다


def test_reviewer_veto_blocks(cfg, db):
    no = Review(issues=[], publishable=False)
    pipe(cfg, db, FakeLLM(reviews=[no, no])).run()
    assert db.rows("SELECT state FROM posts")[0][0] == "REJECTED"
    assert not (cfg.var / "preview" / f"{TOPIC.key}.html").exists()


@pytest.mark.parametrize("arrived,state", [(True, "SCHEDULED"), (False, "FAILED")])
def test_interrupted_publish_is_reconciled(cfg, db, arrived, state):
    class Pub(publishers.FilePublisher):
        def schedule(self, *a):
            if arrived:
                super().schedule(*a)
            raise publishers.PublishError("timeout")
    msg = pipe(cfg, db, pub=Pub(cfg)).run()
    assert "발행 오류" in msg and db.rows("SELECT state FROM posts")[0][0] == "PUBLISHING"
    pipe(cfg, db).sync()
    assert db.rows("SELECT state FROM posts")[0][0] == state


def test_pause_and_budget(cfg, db):
    db.set("paused", 1)
    assert "일시정지" in pipe(cfg, db).run()
    db.set("paused", 0)
    db.add_usage("x", 0, 0, 999)
    msg = pipe(cfg, db, LLM(cfg, db, client=object())).run()
    assert "월 예산" in msg and db.rows("SELECT state FROM posts")[0][0] == "FAILED"


def test_llm_request_and_stop_reasons(cfg, db):
    usage = NS(input_tokens=1_000_000, cache_creation_input_tokens=None, cache_read_input_tokens=0,
               output_tokens=0, server_tool_use=NS(web_search_requests=2))
    seq = [NS(usage=usage, stop_reason="pause_turn", content=["c"], container=NS(id="box"), parsed_output=None),
           NS(usage=usage, stop_reason="end_turn", content=[], container=None, parsed_output="ok"),
           NS(usage=usage, stop_reason="refusal", content=[], container=None, parsed_output=None)]
    sent = []
    client = NS(beta=NS(messages=NS(parse=lambda **k: (sent.append(k), seq.pop(0))[1])))
    llm = LLM(cfg, db, client)
    assert llm.ask("s", "sys", "p", Review, search_domains=["nts.go.kr"]) == "ok"
    assert sent[1]["container"] == "box" and sent[0]["tools"][0]["allowed_domains"] == ["nts.go.kr"]
    assert db.month_cost() == pytest.approx(2 * (5 + .02))
    with pytest.raises(LLMError):
        llm.ask("s", "sys", "p", Review)


def test_render_escapes(cfg):
    out = render.html(draft(summary=["<script>alert(1)</script>"]), SRC, NOW.date())
    assert "<script>" not in out


# ---- 발행 API ----
def test_wordpress(cfg, monkeypatch, tmp_path):
    for k, v in dict(WP_URL="https://b.example", WP_USER="u", WP_APP_PASSWORD="p").items():
        monkeypatch.setenv(k, v)
    calls = []

    def request(method, url, **kw):
        calls.append((method, url, kw))
        body = [] if method == "GET" else {"id": len(calls)}
        return NS(status_code=200, json=lambda: body)
    monkeypatch.setattr(publishers.requests, "request", request)
    img = tmp_path / "a.png"
    img.write_bytes(b"x")
    when = datetime(2027, 1, 6, 8, 5, tzinfo=KST)
    publishers.WordPressPublisher(cfg).schedule("k", "제목", "<p>", "요약", ["세금"], img, when)
    post = calls[-1][2]["json"]
    assert post["status"] == "future" and post["date_gmt"] == "2027-01-05T23:05:00" and post["slug"] == "k"


def test_blogger(cfg, monkeypatch):
    for k in ("BLOGGER_BLOG_ID", "GOOGLE_CLIENT_ID", "GOOGLE_CLIENT_SECRET", "GOOGLE_REFRESH_TOKEN"):
        monkeypatch.setenv(k, "v")
    calls = []

    def request(method, url, **kw):
        calls.append((url, kw))
        return NS(status_code=200, json=lambda: {"access_token": "t", "id": "9"})
    monkeypatch.setattr(publishers.requests, "request", request)
    when = datetime(2027, 1, 6, 8, 5, tzinfo=KST)
    assert publishers.BloggerPublisher(cfg).schedule("k", "제목", "<p>", "", [], None, when) == "9"
    assert calls[1][1]["params"] == {"isDraft": "true"}
    assert calls[2][0].endswith("/posts/9/publish") and calls[2][1]["params"]["publishDate"] == "2027-01-06T08:05:00+09:00"


def test_naver_is_refused(cfg):
    cfg.publisher = "naver"
    with pytest.raises(SystemExit):
        publishers.make(cfg)
