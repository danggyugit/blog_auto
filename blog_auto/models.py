from dataclasses import dataclass, field

from pydantic import BaseModel


@dataclass
class Topic:
    key: str               # 중복 판정 키. 영문/숫자/하이픈만 사용(슬러그로도 쓴다)
    category: str          # seasonal | document | benefit | policy
    title: str
    brief: str = ""
    priority: float = 0
    must_contain: str = ""  # 출처 본문에 꼭 있어야 하는 문자열(예: 올해 연도)
    sources: list = field(default_factory=list)  # 이미 확보한 출처


@dataclass
class Source:
    url: str
    title: str
    text: str


class FoundSource(BaseModel):
    url: str
    why: str


class FoundSources(BaseModel):
    sources: list[FoundSource]


class PolicyItem(BaseModel):
    title: str
    url: str
    published_date: str
    reader_benefit: str


class PolicyItems(BaseModel):
    items: list[PolicyItem]


class Section(BaseModel):
    heading: str
    paragraphs: list[str]
    bullets: list[str]
    table: list[list[str]]


class Faq(BaseModel):
    question: str
    answer: str


class Fact(BaseModel):
    statement: str
    quote: str
    source_url: str


class Draft(BaseModel):
    enough_information: bool
    title: str
    description: str
    summary: list[str]
    sections: list[Section]
    faqs: list[Faq]
    tags: list[str]
    facts: list[Fact]

    def visible_text(self) -> str:
        parts = [self.title, self.description, *self.summary]
        for s in self.sections:
            parts += [s.heading, *s.paragraphs, *s.bullets, *(c for row in s.table for c in row)]
        for f in self.faqs:
            parts += [f.question, f.answer]
        return "\n".join(parts)


class Issue(BaseModel):
    quote_from_draft: str
    problem: str


class Review(BaseModel):
    issues: list[Issue]
    publishable: bool
