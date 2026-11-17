"""Test doubles for the Anthropic client and canned model outputs."""

import json
import re
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx2
from PIL import Image

PROMPT = Path(__file__).resolve().parents[1] / "prompts" / "analyze_food.md"


def prompt_examples() -> list[dict]:
    """The few-shot JSON examples embedded in prompts/analyze_food.md."""
    blocks = re.findall(r"```json\n(.*?)```", PROMPT.read_text(encoding="utf-8"), re.S)
    return [json.loads(b) for b in blocks if '"is_food"' in b and "{{" not in b]


PLOV, CAESAR, EMPTY_PLATE = prompt_examples()


def response(payload: dict | str | None, stop_reason: str = "end_turn") -> SimpleNamespace:
    content = []
    if payload is not None:
        text = payload if isinstance(payload, str) else json.dumps(payload, ensure_ascii=False)
        content.append(SimpleNamespace(type="text", text=text))
    return SimpleNamespace(stop_reason=stop_reason, content=content, stop_details=None)


class FakeAnthropic:
    """Mimics AsyncAnthropic: .messages.create and .beta.messages.create return queued results."""

    def __init__(self, *outcomes):
        self.outcomes = list(outcomes)
        self.messages = SimpleNamespace(create=AsyncMock(side_effect=self._next))
        self.beta = SimpleNamespace(messages=SimpleNamespace(create=AsyncMock(side_effect=self._next)))

    async def _next(self, **kwargs):
        out = self.outcomes.pop(0) if len(self.outcomes) > 1 else self.outcomes[0]
        if isinstance(out, BaseException):
            raise out
        if callable(out):
            return await out(**kwargs)
        return out

    @property
    def calls(self) -> list[dict]:
        return [c.kwargs for c in self.beta.messages.create.call_args_list + self.messages.create.call_args_list]


REQ = httpx2.Request("POST", "https://api.anthropic.com/v1/messages")


def http_response(status: int) -> httpx2.Response:
    return httpx2.Response(status, request=REQ)


def jpeg_bytes(w: int = 3000, h: int = 2000, exif_gps: bool = False, fmt: str = "JPEG") -> bytes:
    img = Image.new("RGB", (w, h), (200, 120, 40))
    out = BytesIO()
    if exif_gps:
        exif = Image.Exif()
        exif[0x010F] = "PhoneMaker"  # Make
        exif[0x0112] = 6  # Orientation: rotate 90 CW
        exif.get_ifd(0x8825)[2] = (41.0, 18.0, 0.0)  # GPSLatitude
        img.save(out, fmt, exif=exif.tobytes())
    else:
        img.save(out, fmt)
    return out.getvalue()
