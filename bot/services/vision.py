"""Claude vision client: builds the request, enforces timeout + retries, validates the JSON."""

from __future__ import annotations

import asyncio
import base64
import json
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import anthropic
import structlog
from pydantic import ValidationError

from bot.services.nutrition import NutritionTable
from bot.services.schemas import ANALYSIS_JSON_SCHEMA, FoodAnalysis

log = structlog.get_logger()

PROMPT_PATH = Path(__file__).resolve().parents[2] / "prompts" / "analyze_food.md"
MAX_TOKENS = 16000
CAPTION_MAX_CHARS = 500
FALLBACK_BETA = "server-side-fallback-2026-07-01"


class VisionError(Exception):
    """kind: 'unavailable' (network/API down, retries exhausted), 'invalid' (bad output twice),
    'refused' (model declined)."""

    def __init__(self, kind: str, detail: str = "") -> None:
        super().__init__(f"{kind}: {detail}")
        self.kind = kind


class _InvalidOutput(Exception):
    pass


def account_problem(status: int, message: str) -> str | None:
    """Russian text for the admins if only they can fix this API error (key, money, model), else None."""
    text = message.lower()
    if status == 401:
        return "ключ API недействителен. Создайте новый и замените ANTHROPIC_API_KEY в Render → Environment."
    if status == 402 or "credit balance" in text:
        return "закончились деньги на балансе Claude. Пополните его в разделе Billing на platform.claude.com."
    if "usage limit" in text:
        return "достигнут лимит расходов Claude. Поднимите его в разделе Limits на platform.claude.com."
    if status == 403:
        return "у ключа API нет доступа. Проверьте ключ и аккаунт на platform.claude.com."
    if status == 404:
        return "модель недоступна. Проверьте CLAUDE_MODEL в Render → Environment."
    return None


@dataclass(frozen=True)
class AnalysisContext:
    lang: str = "ru"
    goal: str | None = None
    kcal_target: int | None = None
    caption: str | None = None


def load_system_prompt(ingredient_keys: list[str] | None = None, path: Path = PROMPT_PATH) -> str:
    text = path.read_text(encoding="utf-8")
    keys = ", ".join(sorted(ingredient_keys)) if ingredient_keys else "(none — always use null)"
    return text.replace("{{SCHEMA}}", json.dumps(ANALYSIS_JSON_SCHEMA, ensure_ascii=False, indent=1)).replace(
        "{{INGREDIENT_KEYS}}", keys
    )


def sanitize_user_text(text: str | None, limit: int = CAPTION_MAX_CHARS) -> str | None:
    """User text goes into an XML-ish data block; neutralize tag characters so it can't close it."""
    if not text:
        return None
    cleaned = text.strip()[:limit].replace("<", "‹").replace(">", "›")
    return cleaned or None


def _context_block(ctx: AnalysisContext) -> str:
    lines = [f"language: {ctx.lang}", f"goal: {ctx.goal or 'unknown'}"]
    if ctx.kcal_target:
        lines.append(f"daily_kcal_target: {ctx.kcal_target}")
    return "<context>\n" + "\n".join(lines) + "\n</context>"


def build_photo_content(images: list[bytes], ctx: AnalysisContext) -> list[dict[str, Any]]:
    content: list[dict[str, Any]] = [
        {
            "type": "image",
            "source": {"type": "base64", "media_type": "image/jpeg",
                       "data": base64.standard_b64encode(img).decode("ascii")},
        }
        for img in images
    ]
    parts = [_context_block(ctx)]
    caption = sanitize_user_text(ctx.caption)
    parts.append(f"<user_caption>\n{caption}\n</user_caption>" if caption else "<user_caption/>")
    n = len(images)
    parts.append(
        "Analyze the food in the photo." if n == 1
        else f"These {n} photos show one meal (possibly from different angles or several plates). "
             "Analyze it as a single meal."
    )
    content.append({"type": "text", "text": "\n\n".join(parts)})
    return content


def build_correction_content(previous: FoodAnalysis, correction: str, ctx: AnalysisContext) -> list[dict[str, Any]]:
    text = "\n\n".join([
        _context_block(ctx),
        "<previous_analysis>\n" + previous.model_dump_json() + "\n</previous_analysis>",
        f"<user_correction>\n{sanitize_user_text(correction)}\n</user_correction>",
        "The photo is no longer available. Recalculate the analysis for the dish and/or weight given in "
        "the user's correction. Set dish.confidence to at least 80 if the user named the dish.",
    ])
    return [{"type": "text", "text": text}]


class VisionClient:
    def __init__(
        self,
        api_key: str,
        model: str,
        timeout_s: float = 45.0,
        retries: int = 2,
        effort: str = "low",
        refusal_fallback: bool = True,
        ingredient_keys: list[str] | None = None,
        backoff_base_s: float = 1.0,
        client: Any = None,
        nutrition: NutritionTable | None = None,
    ) -> None:
        # SDK retries off: we own retries so the 45 s timeout and backoff are predictable.
        self.client = client or anthropic.AsyncAnthropic(api_key=api_key or None, timeout=timeout_s, max_retries=0)
        self.model = model
        self.timeout_s = timeout_s
        self.retries = retries
        self.effort = effort
        self.refusal_fallback = refusal_fallback
        self.backoff_base_s = backoff_base_s
        self.nutrition = nutrition
        # Called with a text for the admins when analysis is down until they act.
        self.on_account_problem: Callable[[str], Awaitable[None]] | None = None
        if ingredient_keys is None and nutrition is not None:
            ingredient_keys = nutrition.keys()
        self.system_prompt = load_system_prompt(ingredient_keys)

    async def analyze_photos(self, images: list[bytes], ctx: AnalysisContext) -> FoodAnalysis:
        return self._normalize(await self._with_retries(build_photo_content(images, ctx), op="photo"))

    async def recalculate(self, previous: FoodAnalysis, correction: str, ctx: AnalysisContext) -> FoodAnalysis:
        return self._normalize(
            await self._with_retries(build_correction_content(previous, correction, ctx), op="correction"))

    def _normalize(self, result: FoodAnalysis) -> FoodAnalysis:
        if self.nutrition is None:
            return result
        return self.nutrition.normalize(result)[0]

    async def _with_retries(self, content: list[dict[str, Any]], op: str) -> FoodAnalysis:
        last_kind, last_detail = "unavailable", ""
        for attempt in range(self.retries + 1):
            if attempt:
                await asyncio.sleep(self.backoff_base_s * 2 ** (attempt - 1))
            started = time.monotonic()
            try:
                result = await asyncio.wait_for(self._request(content), timeout=self.timeout_s)
                log.info("vision_ok", op=op, attempt=attempt, ms=int((time.monotonic() - started) * 1000),
                         is_food=result.is_food)
                return result
            except _InvalidOutput as e:
                last_kind, last_detail = "invalid", str(e)
            except (asyncio.TimeoutError, anthropic.APIConnectionError, anthropic.RateLimitError,
                    anthropic.InternalServerError) as e:
                last_kind, last_detail = "unavailable", type(e).__name__
            except anthropic.APIStatusError as e:
                if e.status_code >= 500:
                    last_kind, last_detail = "unavailable", f"HTTP {e.status_code}"
                else:  # 4xx: our request/config is wrong, retrying won't help
                    log.error("vision_client_error", op=op, status=e.status_code, error=str(e))
                    problem = account_problem(e.status_code, str(e))
                    if problem and self.on_account_problem:
                        await self.on_account_problem(problem)
                    raise VisionError("unavailable", f"HTTP {e.status_code}") from e
            log.warning("vision_retry", op=op, attempt=attempt, kind=last_kind, detail=last_detail[:300])
        raise VisionError(last_kind, last_detail)

    async def _request(self, content: list[dict[str, Any]]) -> FoodAnalysis:
        params: dict[str, Any] = {
            "model": self.model,
            "max_tokens": MAX_TOKENS,
            "system": [{"type": "text", "text": self.system_prompt, "cache_control": {"type": "ephemeral"}}],
            "messages": [{"role": "user", "content": content}],
            "output_config": {"effort": self.effort,
                              "format": {"type": "json_schema", "schema": ANALYSIS_JSON_SCHEMA}},
        }
        if self.refusal_fallback:
            resp = await self.client.beta.messages.create(betas=[FALLBACK_BETA], fallbacks="default", **params)
        else:
            resp = await self.client.messages.create(**params)

        usage = getattr(resp, "usage", None)
        if usage is not None:  # for cost monitoring; cache_read > 0 means the system prompt cache works
            log.info("vision_usage", model=getattr(resp, "model", self.model),
                     input_tokens=getattr(usage, "input_tokens", None),
                     output_tokens=getattr(usage, "output_tokens", None),
                     cache_read=getattr(usage, "cache_read_input_tokens", None),
                     cache_write=getattr(usage, "cache_creation_input_tokens", None))
        if resp.stop_reason == "refusal":
            raise VisionError("refused", str(getattr(resp, "stop_details", "") or ""))
        if resp.stop_reason == "max_tokens":
            raise _InvalidOutput("max_tokens reached")
        text = next((b.text for b in resp.content if getattr(b, "type", None) == "text"), None)
        if not text:
            raise _InvalidOutput("no text block")
        try:
            return FoodAnalysis.model_validate_json(text)
        except ValidationError as e:
            raise _InvalidOutput(f"schema: {e.errors()[:3]}") from e
