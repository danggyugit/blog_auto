"""환경변수 설정과 공식 도메인 목록."""
import os
from dataclasses import dataclass, field
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent.parent
KST = ZoneInfo("Asia/Seoul")

# 출처로 인정하는 기관. 하위 도메인을 포함한다. 여기 없는 URL은 근거로 쓰지 않는다.
OFFICIAL_DOMAINS = [
    "korea.kr", "gov.kr", "nts.go.kr", "hometax.go.kr", "wetax.go.kr", "mois.go.kr",
    "moef.go.kr", "molit.go.kr", "mohw.go.kr", "moel.go.kr", "kdca.go.kr", "mma.go.kr",
    "scourt.go.kr", "iros.go.kr", "easylaw.go.kr", "law.go.kr", "nhis.or.kr", "nps.or.kr",
    "ei.go.kr", "work24.go.kr", "bokjiro.go.kr", "energyv.or.kr", "car365.go.kr",
    "hikorea.go.kr", "immigration.go.kr",
]


def load_env(path: Path = ROOT / ".env") -> None:
    """.env를 읽는다. 이미 설정된 환경변수가 우선한다."""
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        value = value.split(" #", 1)[0].strip().strip("'\"")
        if value:
            os.environ.setdefault(key.strip(), value)


def _env(name, default=""):
    return field(default_factory=lambda: os.environ.get(name) or default)


@dataclass
class Config:
    model: str = _env("BLOG_MODEL")
    price_in: float = _env("BLOG_PRICE_IN", "5")
    price_out: float = _env("BLOG_PRICE_OUT", "25")
    monthly_budget: float = _env("BLOG_MONTHLY_BUDGET_USD", "30")
    publisher: str = _env("BLOG_PUBLISHER", "file")
    data_go_kr_key: str = _env("DATA_GO_KR_KEY")
    posts_per_day: int = _env("BLOG_POSTS_PER_DAY", "1")
    hours: str = _env("BLOG_HOURS", "7-22")
    min_gap: int = _env("BLOG_MIN_GAP_MIN", "120")
    font: str = _env("BLOG_FONT", "/usr/share/fonts/truetype/nanum/NanumGothicBold.ttf")
    webhook: str = _env("BLOG_WEBHOOK")
    var: Path = _env("BLOG_VAR", "var")

    def __post_init__(self):
        self.price_in, self.price_out = float(self.price_in), float(self.price_out)
        self.monthly_budget = float(self.monthly_budget)
        self.posts_per_day, self.min_gap = int(self.posts_per_day), int(self.min_gap)
        self.start_hour, self.end_hour = (int(x) for x in self.hours.split("-"))
        if not 0 <= self.start_hour < self.end_hour <= 24:
            raise ValueError("BLOG_HOURS는 7-22 형식이어야 합니다")
        self.var = Path(self.var)
        if not self.var.is_absolute():
            self.var = ROOT / self.var
        self.var.mkdir(parents=True, exist_ok=True)
