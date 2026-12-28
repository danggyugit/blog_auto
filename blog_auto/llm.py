"""Claude 호출. 구조화 출력, 비용 기록, 월 예산 차단을 한곳에서 처리한다."""
import anthropic
import pydantic

SEARCH_USD = 0.01  # 웹 검색 1회당


class LLMError(RuntimeError):
    """이번 주제만 포기하면 되는 오류."""


class BudgetExceeded(RuntimeError):
    """월 예산 도달. 실행 전체를 멈춘다."""


class LLM:
    def __init__(self, cfg, db, client=None):
        if not cfg.model:
            raise SystemExit("BLOG_MODEL이 비어 있습니다. .env에 Claude 모델 ID를 넣으세요.")
        self.cfg, self.db = cfg, db
        self.client = client or anthropic.Anthropic()

    def ask(self, step, system, prompt, schema, effort="medium", search_domains=None):
        if self.db.month_cost() >= self.cfg.monthly_budget:
            raise BudgetExceeded(f"월 예산 ${self.cfg.monthly_budget} 도달")
        messages = [{"role": "user", "content": prompt}]
        extra = {}
        if search_domains:
            extra["tools"] = [{"type": "web_search_20260318", "name": "web_search",
                               "max_uses": 5, "allowed_domains": search_domains}]
        for _ in range(5):
            try:
                r = self.client.beta.messages.parse(
                    model=self.cfg.model, max_tokens=16000, system=system, messages=messages,
                    output_config={"effort": effort}, output_format=schema,
                    betas=["server-side-fallback-2026-07-01"], fallbacks="default", **extra)
            except pydantic.ValidationError as e:
                raise LLMError(f"{step}: 응답 형식 오류") from e
            except (anthropic.RateLimitError, anthropic.APIConnectionError,
                    anthropic.InternalServerError) as e:
                raise LLMError(f"{step}: 일시적 API 오류 {type(e).__name__}") from e
            self._record(step, r.usage)
            if r.stop_reason != "pause_turn":
                break
            messages.append({"role": "assistant", "content": r.content})
            if r.container:
                extra["container"] = r.container.id
        if r.stop_reason != "end_turn" or r.parsed_output is None:
            raise LLMError(f"{step}: 사용할 수 없는 응답({r.stop_reason})")
        return r.parsed_output

    def _record(self, step, u):
        # 캐시 토큰도 입력 단가로 계산해 비용을 적게 잡지 않는다
        tin = u.input_tokens + (u.cache_creation_input_tokens or 0) + (u.cache_read_input_tokens or 0)
        searches = u.server_tool_use.web_search_requests if u.server_tool_use else 0
        usd = (tin * self.cfg.price_in + u.output_tokens * self.cfg.price_out) / 1e6 + searches * SEARCH_USD
        self.db.add_usage(step, tin, u.output_tokens, usd)
