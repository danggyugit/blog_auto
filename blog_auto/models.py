from dataclasses import dataclass

from pydantic import BaseModel, ConfigDict


@dataclass
class Topic:
    key: str               # 중복 판정 키. 영문/숫자/하이픈만 사용(슬러그로도 쓴다)
    category: str          # seasonal | document | benefit | policy
    title: str
    brief: str = ""
    priority: float = 0
    must_contain: str = ""  # 출처 본문에 꼭 있어야 하는 문자열(예: 올해 연도)


@dataclass
class Source:
    url: str
    title: str
    text: str


class Section(BaseModel):
    model_config = ConfigDict(extra="forbid")
    heading: str
    paragraphs: list[str] = []
    bullets: list[str] = []
    table: list[list[str]] = []


class Faq(BaseModel):
    model_config = ConfigDict(extra="forbid")
    question: str
    answer: str


class Fact(BaseModel):
    model_config = ConfigDict(extra="forbid")
    statement: str
    quote: str
    source_url: str


class Draft(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str
    description: str
    summary: list[str]
    sections: list[Section]
    faqs: list[Faq] = []
    tags: list[str]
    facts: list[Fact]

    def visible_text(self) -> str:
        parts = [self.title, self.description, *self.summary]
        for s in self.sections:
            parts += [s.heading, *s.paragraphs, *s.bullets, *(c for row in s.table for c in row)]
        for f in self.faqs:
            parts += [f.question, f.answer]
        return "\n".join(parts)

