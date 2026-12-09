from enum import StrEnum
from functools import lru_cache
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import AliasChoices, Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class RunMode(StrEnum):
    POLLING = "polling"
    WEBHOOK = "webhook"


class Settings(BaseSettings):
    """All configuration comes from environment / .env. No secrets in code."""

    model_config = SettingsConfigDict(
        env_file=".env", env_file_encoding="utf-8", extra="ignore", populate_by_name=True
    )

    bot_token: SecretStr
    run_mode: RunMode = RunMode.POLLING
    # Polling refuses to start while a webhook is set (the bot runs on the server).
    # true = take the bot off the server on purpose: the webhook is deleted.
    force_polling: bool = False
    # Render sets RENDER_EXTERNAL_URL (https://<name>.onrender.com) itself, so on Render
    # WEBHOOK_BASE_URL can stay unset.
    webhook_base_url: str = Field("", validation_alias=AliasChoices("WEBHOOK_BASE_URL", "RENDER_EXTERNAL_URL"))
    webhook_path: str = "/tg/webhook"
    webhook_secret: SecretStr = SecretStr("")
    web_host: str = "0.0.0.0"
    # Render (and most PaaS) tell the app which port to listen on via PORT.
    web_port: int = Field(8080, validation_alias=AliasChoices("PORT", "WEB_PORT"))

    anthropic_api_key: SecretStr = SecretStr("")
    claude_model: str = "claude-opus-5-5"
    claude_effort: str = "low"  # low | medium | high — speed vs. depth of reasoning
    claude_refusal_fallback: bool = True  # server-side fallback model if the main one declines
    vision_timeout_s: float = 45.0
    vision_retries: int = 2

    database_url: str = "sqlite+aiosqlite:///./var/foodscan.db"

    free_daily_limit: int = 5  # 0 = no limit
    max_file_mb: int = 10
    # Comma-separated Telegram user ids with unlimited analyses (owner, testers).
    # Admins also receive /paysupport requests and can /refund.
    admin_ids: str = ""
    # Premium via Telegram Stars: price per period (0 = premium disabled) and period length.
    premium_price_stars: int = 300
    premium_days: int = 30
    # Shared secret for POST /cron/tick (reminders). Empty = endpoint disabled.
    cron_secret: SecretStr = SecretStr("")
    # Partner Telegram channel shown as a button (welcome, /help, limit reached). Empty = no button.
    channel_url: str = "https://t.me/zhit_dolgo_vkusno"
    # Instagram profile suggested after the user's 3rd scan. Empty = no suggestion.
    instagram_url: str = "https://www.instagram.com/lets_lose_weight_with_pleasure/"
    # Defines "today" for the diary and the daily limit. Telegram doesn't expose user time zones.
    timezone: str = "Asia/Tashkent"

    @field_validator("timezone")
    @classmethod
    def _tz(cls, v: str) -> str:
        try:
            ZoneInfo(v)
        except (ZoneInfoNotFoundError, ValueError) as e:
            raise ValueError(f"unknown time zone: {v!r}") from e
        return v

    @property
    def tz(self) -> ZoneInfo:
        return ZoneInfo(self.timezone)

    @field_validator("admin_ids")
    @classmethod
    def _admins(cls, v: str) -> str:
        for part in v.split(","):
            if part.strip() and not part.strip().isdigit():
                raise ValueError(f"ADMIN_IDS must be comma-separated numeric ids, got {part.strip()!r}")
        return v

    @property
    def admin_id_set(self) -> frozenset[int]:
        return frozenset(int(p) for p in self.admin_ids.split(",") if p.strip())

    log_level: str = "INFO"
    log_json: bool = False


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]
