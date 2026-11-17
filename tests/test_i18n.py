import re

import pytest

from bot.i18n import LANGS, LOCALES, Translator, detect_lang


def test_all_locales_have_same_keys():
    base = set(LOCALES["ru"])
    for code in LANGS:
        assert set(LOCALES[code]) == base, code


def test_placeholders_match_across_locales():
    ph = re.compile(r"\{(\w+)\}")
    for key, text in LOCALES["ru"].items():
        expected = set(ph.findall(text))
        for code in LANGS:
            assert set(ph.findall(LOCALES[code][key])) == expected, (code, key)


@pytest.mark.parametrize("code,expected", [("ru", "ru"), ("uz", "uz"), ("en-US", "en"), ("de", "ru"), (None, "ru")])
def test_detect_lang(code, expected):
    assert detect_lang(code) == expected


def test_translator_format_and_fallback():
    assert Translator("en")("err_number", lo=1, hi=2) == "Enter a number from 1 to 2, or tap “Skip”."
    assert Translator("xx").lang == "ru"
    assert Translator("en")("no_such_key") == "no_such_key"
