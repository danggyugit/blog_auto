# blog_auto

공식 자료로 글을 쓰고, 검증하고, 예약 발행까지 사람 없이 처리하는 블로그 자동 운영 프로그램입니다.

## 하루 흐름

`python -m blog_auto run`을 하루 한 번 실행하면 다음 날 글이 예약됩니다.

1. 지난 예약이 실제로 공개됐는지 확인
2. 주제 선정: 마감이 가까운 시즌 글이 먼저, 그다음은 비중이 모자란 분류
3. 공식 기관 페이지만 검색해 본문 확보
4. 작성 → 코드 검문 → 별도 AI 검수. 문제가 있으면 한 번만 고쳐 쓰고, 그래도 걸리면 폐기 후 다음 주제로 이동
5. 발행 시간대 안에서 무작위 시각에 예약(플랫폼의 예약 기능 사용)

코드 검문은 인용문이 출처에 그대로 있는지, 본문의 단위 붙은 숫자가 모두 출처에 있는지, 시즌 글의 출처가 해당 연도 자료인지, 기존 글과 제목이 겹치는지 등을 봅니다.

## 다루는 주제

| 분류 | 근거 자료 |
|---|---|
| 시즌 정보 | `data/calendar.yaml`의 시기 + 공식 페이지 |
| 민원서류 | `data/documents.yaml`의 서류 + 공식 안내 페이지 |
| 정부 혜택 | 공공데이터포털 "공공서비스(혜택) 정보" API |
| 정책 변경 | 최근 7일 공식 보도자료 |

## 제외한 것

사람이 개입해야 하거나 약관상 자동화할 수 없는 대상입니다.

| 대상 | 이유 |
|---|---|
| 네이버 블로그 발행 | 공식 글쓰기 API가 2020년에 종료됐고, 약관이 사전 허락 없는 자동 게시를 금지 |
| 티스토리 발행 | 글쓰기 API 종료 |
| 일반 뉴스·사건 이슈 | 기사 저작권, 오보와 명예훼손 위험을 자동으로 걸러낼 수 없음 |
| 로그인 이후 화면을 따라 하는 설명 | 자동으로 화면을 확인할 수 없음 |
| 네이버 검색 API 기반 키워드 분석 | 약관이 결과를 AI에 입력하는 것을 금지 |

글별 조회수 분석과 기존 글 자동 갱신은 아직 없습니다.

## 설치

```bash
sudo apt install fonts-nanum
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
cp .env.example .env
```

`.env`를 채운 뒤 `BLOG_PUBLISHER=file`로 먼저 실행하면 `var/preview/`에 HTML이 저장됩니다.
결과가 괜찮으면 `wordpress` 또는 `blogger`로 바꾸세요. 시험에서 쓴 주제도 '사용함'으로 기록되므로 실제 운영 때는 `BLOG_VAR`를 새 폴더로 지정합니다.

- **WordPress**: HTTPS 사이트, 글쓴이 이상의 계정, 응용 프로그램 비밀번호가 필요합니다.
- **Blogger**: Google Cloud에서 Blogger API를 켜고 OAuth 갱신 토큰을 발급합니다. 이미지 업로드 API가 없어 썸네일은 붙지 않습니다.

## 자동 실행

매일 06:10에 실행하는 crontab 예시입니다(서버 시간대가 한국일 때).

```
10 6 * * * cd /path/to/blog_auto && .venv/bin/python -m blog_auto run >> var/run.log 2>&1
```

## 명령

| 명령 | 하는 일 |
|---|---|
| `python -m blog_auto run` | 하루치 전체 실행 |
| `python -m blog_auto sync` | 예약 글 공개 여부만 확인 |
| `python -m blog_auto topics` | 시즌·서류 주제 순서 보기(API 비용 없음) |
| `python -m blog_auto status` | 최근 글과 이달 비용 |
| `python -m blog_auto pause` / `resume` | 새 글 생성 중지 / 재개 |
| `streamlit run dashboard.py` | 대시보드. 로그인 기능이 없으니 외부에 공개하지 마세요 |

월 비용이 `BLOG_MONTHLY_BUDGET_USD`에 닿으면 생성을 멈춥니다. 호출 직전에 확인하므로 마지막 호출만큼 조금 넘을 수 있습니다.
