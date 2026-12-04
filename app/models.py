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
