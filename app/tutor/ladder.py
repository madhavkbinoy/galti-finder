"""The five-level hint ladder. Pure data: no AI, no state.

Each level escalates how much the tutor gives away. Level 4 is the only one
allowed to show the corrected line; see state_machine.allow_corrected_step.
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class Level:
    level: int
    name: str
    move: str                # Probing | Focus | Telling
    instruction: str         # written to the responder prompt; {n}/{n-1} are substituted


LEVELS = [
    Level(0, "Point", "Probing",
          "Point at line {n} (it is circled on their page). Ask them to compare it with the line before, "
          "or to check it by reversing the step (e.g. multiply the bracket back out). "
          "Do not say what the mistake is."),
    Level(1, "Why", "Focus",
          "Ask ONE question about the specific rule or concept involved in line {n}, so that answering it "
          "reveals the mistake. Do not state the rule."),
    Level(2, "Parallel example", "Probing",
          "Show a tiny worked example of the SAME concept, using a different variable letter (e.g. y or t, "
          "never the letter in their question) and different, simpler numbers (not from their question), "
          "so it can never contain their actual answer, then ask them to do the same to their line {n}."),
    Level(3, "What", "Focus",
          "Tell them exactly which operation to perform on line {n-1} to get a correct line {n} "
          "(e.g. \"take -1 out of -x + 3\"), but not the resulting line."),
    Level(4, "Fix the step", "Telling",
          "Show the corrected line {n} (given below), explain in one sentence why this line is correct (about this line only, not a general rule), then ask "
          "them to carry on to the end themselves."),
]

MAX_LEVEL = 4

# Same five names/moves as LEVELS, but every instruction points at the NEXT
# step after the student's last correct line, not at fixing line {n} - used
# once the phase moves to "finish" (see state_machine/responder, Phase 5a).
FINISH_LEVELS = [
    Level(0, "Point", "Probing",
          "Ask what they think the next step is after their last correct line, or what they notice "
          "about the expression or equation they now have. Do not say what the next step is."),
    Level(1, "Why", "Focus",
          "Ask ONE question about the concept the next step needs (e.g. the zero-product rule), so that "
          "answering it reveals the next step. Do not state the rule."),
    Level(2, "Parallel example", "Probing",
          "Show the same move on a tiny example, using a different variable letter (e.g. y or t, never "
          "the letter in their question) and different, simpler numbers, then ask them to apply the same "
          "move to their own working."),
    Level(3, "What", "Focus",
          "Name exactly which operation produces the next step (e.g. \"take 2x out as a common factor\"), "
          "but not the resulting line."),
    Level(4, "Fix the step", "Telling",
          "Show exactly ONE next step from the reference solution (never the final answer), explain in "
          "one sentence why this step is correct (about this step only, not a general rule), then ask them to continue from there themselves."),
]
