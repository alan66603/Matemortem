"""Both GUI languages define the same strings, and every key used exists."""

import re
from pathlib import Path

from matemortem.models import Category

STATIC = Path(__file__).parents[1] / "src" / "matemortem" / "web" / "static" / "js"


def _dictionaries():
    text = (STATIC / "i18n.js").read_text(encoding="utf-8")
    blocks = re.split(r'^\s{2}(?:"zh-TW"|en): \{$', text, flags=re.M)[1:3]
    return [set(re.findall(r'^\s{4}"([\w.]+)":', b, flags=re.M)) for b in blocks]


def test_languages_have_the_same_keys():
    zh, en = _dictionaries()
    assert zh, "no keys parsed"
    assert zh - en == set(), "missing in English"
    assert en - zh == set(), "missing in Chinese"


def test_every_static_key_used_exists():
    keys = _dictionaries()[0]
    used = set()
    for path in STATIC.rglob("*.js"):
        used |= set(re.findall(r'\bt\("([\w.]+)"', path.read_text(encoding="utf-8")))
    assert used - keys == set()


def test_every_category_has_a_label_and_a_prompt():
    keys = _dictionaries()[0]
    for c in Category:
        assert f"cat.{c.value}" in keys
        assert f"drills.prompt.{c.value}" in keys
