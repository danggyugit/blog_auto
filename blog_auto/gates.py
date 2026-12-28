"""코드로 하는 발행 검문. 모델 판단과 별개로, 하나라도 걸리면 발행하지 않는다."""
import re
from difflib import SequenceMatcher

UNITS = "%|퍼센트|억원|천만원|백만원|만원|천원|원|년|월|일|세|시간|시|분|회|통|명|인|개월|주|배|호|조"
NUM = re.compile(rf"(\d[\d,]*(?:\.\d+)?)\s*({UNITS})")
BANNED = ("충격", "경악", "무조건 받", "100% 보장", "제가 직접", "직접 해보니", "직접 해 봤", "AI 언어 모델", "[여기", "TODO")


def squash(s: str) -> str:
    return re.sub(r"\s+", "", s)


def numbers(text: str) -> set:
    # "1~3월" -> "1월~3월", "2027.3.1." -> "2027년 3월 1일"
    text = re.sub(rf"(\d+)\s*[~∼～-]\s*(\d+)\s*({UNITS})", r"\1\3~\2\3", text)
    text = re.sub(r"(\d{4})\s*[.\-/]\s*(\d{1,2})\s*[.\-/]\s*(\d{1,2})", r"\1년 \2월 \3일 ", text)
    text = re.sub(r"(?<![\d.])(\d{1,2})\.\s*(\d{1,2})\.", r"\1월 \2일 ", text)
    out = set()
    for n, unit in NUM.findall(text):
        n = n.replace(",", "")
        n = str(float(n)).rstrip("0").rstrip(".") if "." in n else str(int(n))
        out.add(n + {"퍼센트": "%"}.get(unit, unit))
    return out


def check(draft, sources, topic, past_titles=()) -> list[str]:
    p = []
    text = draft.visible_text()
    corpus = "\n".join(s.text for s in sources)
    if not draft.enough_information:
        p.append("공식 자료 부족")
    if topic.must_contain and topic.must_contain not in corpus:
        p.append(f"출처에 {topic.must_contain}년 자료가 없음")
    if not 10 <= len(draft.title) <= 60:
        p.append("제목 길이가 10~60자를 벗어남")
    if len(text) < 800:
        p.append("본문이 800자보다 짧음")
    if not 3 <= len(draft.sections) <= 8:
        p.append("소제목 수가 3~8개를 벗어남")
    if any(not s.heading.strip() or not (s.paragraphs or s.bullets or s.table) for s in draft.sections):
        p.append("비어 있는 문단이 있음")
    if any(len({len(r) for r in s.table}) > 1 for s in draft.sections):
        p.append("표의 열 수가 맞지 않음")
    if re.search(r"https?://|<[a-zA-Z/]|\*\*|^#", text, re.M):
        p.append("본문에 URL이나 마크업이 섞임")
    p += [f"금지 표현: {w}" for w in BANNED if w in text]

    # 1) 인용문이 실제 출처에 있는가
    by_url = {s.url: squash(s.text) for s in sources}
    if len(draft.facts) < 3:
        p.append("근거 인용이 3개 미만")
    for f in draft.facts:
        q = squash(f.quote)
        if len(q) < 8 or q not in by_url.get(f.source_url, ""):
            p.append(f"출처에 없는 인용: {f.quote[:60]}")
    # 2) 본문의 모든 숫자가 출처에 있는가
    if missing := numbers(text) - numbers(corpus):
        p.append("출처에 없는 숫자: " + ", ".join(sorted(missing)))
    # 3) 이미 쓴 글과 제목이 겹치는가
    for t in past_titles:
        if SequenceMatcher(None, squash(draft.title), squash(t)).ratio() > .85:
            p.append(f"기존 글과 제목이 유사: {t}")
    return p
