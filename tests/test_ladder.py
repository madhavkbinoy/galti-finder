"""app/tutor/ladder.py is pure data (ground rule 4: no AI import) describing
the five-level hint ladder. The one behaviour worth pinning down here is the
3d fix: a level-2 "parallel example" must never be able to leak the answer
by accidentally reusing the student's own variable letter or numbers.
"""

import ast
from pathlib import Path

from app.tutor.ladder import LEVELS, MAX_LEVEL


LADDER_PATH = Path(__file__).resolve().parent.parent / "app" / "tutor" / "ladder.py"


def test_no_ai_import():
    tree = ast.parse(LADDER_PATH.read_text())
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module and "llm" in node.module:
            raise AssertionError(f"ladder.py must not import AI modules, found: {node.module}")
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert "llm" not in alias.name


def test_five_levels_in_order():
    assert [level.level for level in LEVELS] == [0, 1, 2, 3, 4]
    assert MAX_LEVEL == 4


def test_level_two_parallel_example_requires_different_letter_and_numbers():
    level2 = LEVELS[2]
    assert level2.name == "Parallel example"
    instruction = level2.instruction.lower()
    assert "different variable letter" in instruction
    assert "different" in instruction and "numbers" in instruction
    # must not hardcode a specific pair of substitute values other than examples
    assert "{n}" in level2.instruction


def test_level_four_is_the_only_telling_move():
    telling = [level for level in LEVELS if level.move == "Telling"]
    assert [level.level for level in telling] == [4]
