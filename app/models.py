"""Shared data shapes. Every module passes these, never loose dicts."""

from typing import List, Literal, Optional

from pydantic import BaseModel, Field

# equation   - one equation, or alternatives joined by "or" (x = 2 or x = 3)
# system     - equations that hold together (simultaneous equations)
# expression - an expression being rewritten (e.g. one link of an identity proof)
# arithmetic - a numeric calculation; checked on its own (22/7 * 49 = 154)
# reasoning  - words, reasons, "Let x be..."; not machine-checkable
LineKind = Literal["equation", "system", "expression", "arithmetic", "reasoning"]
QuestionMode = Literal["photo", "same_page", "typed"]


class TaggedImage(BaseModel):
    id: str                                   # "q", "w1", "w2", ...
    role: Literal["question", "working"]
    page: Optional[int] = None                # working page number, 1-based
    width: int
    height: int
    jpeg: bytes = Field(repr=False)


class Line(BaseModel):
    index: int                                # 1-based, continuous across pages
    written: str                              # exactly as the student wrote it
    sympy: Optional[str] = None
    kind: LineKind = "reasoning"
    image_id: str
    box_2d: Optional[List[int]] = None        # [ymin, xmin, ymax, xmax], 0-1000
    sympy_ok: Optional[bool] = None           # filled in by the checker


class Transcript(BaseModel):
    question_text: str
    question_sympy: Optional[str] = None
    question_kind: LineKind = "reasoning"
    question_source: QuestionMode
    has_diagram: bool = False
    diagram_description: Optional[str] = None
    lines: List[Line] = []


# careless     - a slip they'd likely catch on a second look
# misinterpret - misread the question
# right_idea   - right method, flawed execution
# imprecise    - sloppy notation or an incomplete step
# guess        - no real method behind the line
# none         - no error
UnderstandingType = Literal["careless", "misinterpret", "right_idea", "imprecise", "guess", "none"]


class Reference(BaseModel):
    steps: List[str] = []                # numbered reference solution, plain text
    final_answer: str = ""               # human-readable, e.g. "x = 1/2, x = 3"
    final_sympy: Optional[str] = None    # SymPy syntax, same conventions as transcribe.txt
    final_kind: LineKind = "equation"
    answer_forms: List[str] = []         # short strings the leak guard searches for


class Diagnosis(BaseModel):
    first_error_line: int = -1           # 1-based line index, or -1 when no error
    error_description: str = ""          # one line, about the student's step (never the final answer)
    correct_so_far: str = ""             # what the student did right before the error
    understanding_type: UnderstandingType = "none"
    confidence: Literal["high", "medium", "low"] = "medium"
    corrected_step: Optional[str] = None  # PRIVATE: what the broken line should be; only shown at ladder level 4
    corrected_step_sympy: Optional[str] = None
    takeaway: str = ""                   # one-sentence rule to remember, shown at the end


class ErrorLocation(BaseModel):
    line: Optional[int] = None           # None when there is no error
    image_id: Optional[str] = None
    box_2d: Optional[List[int]] = None
    source: Literal["agree", "sympy", "ai", "none"] = "none"
    confident: bool = False
    mode: Literal["tutor", "ask_to_explain", "no_error"] = "no_error"


class Analysis(BaseModel):
    transcript: Transcript               # with sympy_ok filled in on each line
    reference: Reference
    diagnosis: Diagnosis
    location: ErrorLocation


# correct      - produced the goal itself (the fixed line, or the final answer)
# progress     - answered a hint/sub-question correctly or showed understanding,
#                but did not produce the goal itself (e.g. "yes" to a worked
#                example, or a valid next step that isn't the final answer yet)
# incorrect    - still wrong
# confused     - they said they don't understand
# question     - they asked something, rather than attempting the step
# off_topic    - unrelated to the maths
# wants_answer - they asked for the final answer outright
Label = Literal["correct", "progress", "incorrect", "confused", "question", "off_topic", "wants_answer"]
# "spot" (BUILD_PLAN "Phase 5b"): the student is asked to find the broken
# line themselves before it is revealed. Pure code, no AI call.
Phase = Literal["awaiting_confirm", "spot", "fix_line", "finish", "explain", "done"]
Language = Literal["English", "Hindi", "Hinglish"]


class Assessment(BaseModel):
    label: Label
    student_math_sympy: Optional[str] = None
    student_math_kind: LineKind = "reasoning"
    note: str = ""                       # short phrase on what they think


class Directive(BaseModel):
    level: int
    phase: Phase
    situation: str                       # key into SITUATIONS (tutor/state_machine.py)
    allow_corrected_step: bool = False


class Plan(BaseModel):
    error_type: str = ""
    strategy: str = ""
    intention: str = ""


class TutorReply(BaseModel):
    plan: Plan
    message: str


class HistoryItem(BaseModel):
    role: Literal["tutor", "student"]
    text: str
    label: Optional[str] = None
    level: Optional[int] = None
    verified: Optional[bool] = None
    plan: Optional[Plan] = None


class SessionState(BaseModel):
    id: str
    language: Language = "English"
    mode: QuestionMode
    images: List[TaggedImage]
    student_question: Optional[str] = None
    transcript: Transcript
    reference: Optional[Reference] = None
    diagnosis: Optional[Diagnosis] = None
    location: Optional[ErrorLocation] = None
    phase: Phase = "awaiting_confirm"
    ladder_level: int = 0
    stuck_count: int = 0
    spot_attempts: int = 0          # wrong guesses in the "find it yourself" stage
    last_good_sympy: Optional[str] = None   # the student's latest verified line in the finish phase
    last_good_kind: LineKind = "reasoning"
    last_good_text: Optional[str] = None    # how the student wrote it, for the tutor's context
    takeaway_display: Optional[str] = None  # the takeaway as shown on the done card, in the student's language
    history: List[HistoryItem] = []
    llm_calls: int = 0
    calls: List[dict] = []        # per-call log: task, model, seconds, cached, fallbacks, stage
