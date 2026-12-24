"""The review page's wording (PBI-24): every flag type has a title, and each score
level reads as in the prompt the AI scores with."""

import re

from vivacode.ai.prompts import load_prompt
from vivacode.models.reviews import FLAG_TYPES
from vivacode.scoring.scorer import CRITERIA, LEVEL_TEXT
from vivacode.services.reviews import _FLAG_TITLES


def test_every_flag_type_has_a_title() -> None:
    assert set(_FLAG_TITLES) == set(FLAG_TYPES)


def test_level_text_is_the_scoring_prompts_rubric() -> None:
    # Each criterion is a "- `name` (...):" line, then one "  - 0: ..." line per level.
    rubric = {
        name: tuple(re.findall(r"^  - \d: (.+)$", levels, re.MULTILINE))
        for name, levels in re.findall(
            r"^- `(\w+)` \(.*\):\n((?:  - \d: .+\n?)+)", load_prompt("scoring").system, re.MULTILINE
        )
    }

    assert tuple(rubric) == CRITERIA
    assert rubric == LEVEL_TEXT
