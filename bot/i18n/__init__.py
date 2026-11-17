import json
from pathlib import Path

LANGS = ("ru", "uz", "en")
DEFAULT_LANG = "ru"

_DIR = Path(__file__).parent
LOCALES: dict[str, dict[str, str]] = {
    code: json.loads((_DIR / f"{code}.json").read_text(encoding="utf-8")) for code in LANGS
}


def detect_lang(language_code: str | None) -> str:
    """Map Telegram's language_code to a supported language."""
    code = (language_code or "").split("-")[0].lower()
    return code if code in LANGS else DEFAULT_LANG


class Translator:
    def __init__(self, lang: str) -> None:
        self.lang = lang if lang in LOCALES else DEFAULT_LANG

    def __call__(self, key: str, **kwargs: object) -> str:
        text = LOCALES[self.lang].get(key) or LOCALES[DEFAULT_LANG].get(key) or key
        return text.format(**kwargs) if kwargs else text
