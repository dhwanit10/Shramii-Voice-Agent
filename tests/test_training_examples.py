"""Checks the illustrative examples in outputs/training_examples.jsonl."""

import json
import re
from pathlib import Path

import pytest

from app.schemas import RepairDetails
from app.services.extraction import SLOT_VALUES, SLOT_WORDS

PATH = Path(__file__).parents[1] / "outputs" / "training_examples.jsonl"
DEVANAGARI = re.compile(r"[\u0900-\u097F]")


def read_lines() -> list[str]:
    return PATH.read_text(encoding="utf-8").splitlines()


def examples() -> list[dict]:
    return [json.loads(line) for line in read_lines()]


def test_file_has_ten_lines_of_plain_utf8() -> None:
    raw = PATH.read_bytes()
    assert not raw.startswith(b"\xef\xbb\xbf")
    assert b"\\u" not in raw
    assert len(read_lines()) == 10


@pytest.mark.parametrize("number", range(10))
def test_example_is_valid(number: int) -> None:
    example = json.loads(read_lines()[number])
    assert set(example) == {"input", "output"}
    assert example["input"].strip()

    output = example["output"]
    assert set(output) == set(RepairDetails.model_fields)
    details = RepairDetails.model_validate(output, strict=True)

    assert details.preferred_slot is None or details.preferred_slot in SLOT_VALUES | SLOT_WORDS
    if details.is_urgent or not details.is_clear:
        assert details.needs_human
    if details.needs_human:
        assert details.reason
    else:
        assert details.reason is None


def test_examples_cover_three_ways_of_speaking() -> None:
    spoken = [(e["input"], e["output"]["language"]) for e in examples()]
    assert any(DEVANAGARI.search(text) and language == "Hindi" for text, language in spoken)
    # Hinglish is Hindi written in English letters.
    assert any(not DEVANAGARI.search(text) and language == "Hindi" for text, language in spoken)
    assert any(language == "English" for _, language in spoken)
