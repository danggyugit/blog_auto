"""초안 -> HTML, 썸네일."""
from html import escape as e

from PIL import Image, ImageDraw, ImageFont

COLORS = {"seasonal": "#1f5fae", "document": "#23705a", "benefit": "#a14a1d", "policy": "#4a4a8a"}
LABELS = {"seasonal": "시기별 필수 정보", "document": "민원서류 안내", "benefit": "정부 혜택", "policy": "정책 변경"}


def html(draft, sources, today) -> str:
    out = ["<ul>", *(f"<li><strong>{e(x)}</strong></li>" for x in draft.summary), "</ul>"]
    for s in draft.sections:
        out.append(f"<h2>{e(s.heading)}</h2>")
        out += [f"<p>{e(x)}</p>" for x in s.paragraphs]
        if s.bullets:
            out += ["<ul>", *(f"<li>{e(x)}</li>" for x in s.bullets), "</ul>"]
        if s.table:
            head, *body = s.table
            out.append("<table><thead><tr>" + "".join(f"<th>{e(c)}</th>" for c in head) + "</tr></thead><tbody>")
            out += ["<tr>" + "".join(f"<td>{e(c)}</td>" for c in r) + "</tr>" for r in body]
            out.append("</tbody></table>")
    if draft.faqs:
        out.append("<h2>자주 묻는 질문</h2>")
        for f in draft.faqs:
            out.append(f"<h3>{e(f.question)}</h3><p>{e(f.answer)}</p>")
    out.append("<h2>공식 출처</h2><ul>")
    out += [f'<li><a href="{e(s.url, quote=True)}" rel="noopener">{e(s.title)}</a></li>' for s in sources]
    out.append(f"</ul><p><small>정보 확인일: {today}. 이 글은 위 공식 자료를 바탕으로 AI가 작성했습니다. "
               "신청 전에 해당 기관의 최신 안내를 확인하세요.</small></p>")
    return "\n".join(out)


def thumbnail(title, category, font_path, path):
    im = Image.new("RGB", (1200, 630), COLORS[category])
    d = ImageDraw.Draw(im)
    small, big = ImageFont.truetype(font_path, 36), ImageFont.truetype(font_path, 72)
    d.text((80, 80), LABELS[category], font=small, fill="#ffffff")
    d.line((80, 140, 200, 140), fill="#ffffff", width=4)
    lines, line = [], ""
    for word in title.split():
        trial = f"{line} {word}".strip()
        if line and d.textlength(trial, font=big) > 1040:
            lines.append(line)
            line = word
        else:
            line = trial
    lines.append(line)
    size = 72
    while len(lines) * size * 1.35 > 400 or max(d.textlength(x, font=big) for x in lines) > 1040:
        size -= 4
        big = ImageFont.truetype(font_path, size)
    for i, x in enumerate(lines):
        d.text((80, 190 + i * size * 1.35), x, font=big, fill="#ffffff")
    im.save(path)
    return path
