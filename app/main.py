"""FastAPI routes. Thin: all logic lives in service.py and the modules it
calls. See BUILD_PLAN 3.10.
"""

import base64
import logging
import os
from pathlib import Path
from typing import List, Optional

from fastapi import FastAPI, File, Form, UploadFile
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import service
from .models import TaggedImage
from .tutor.ladder import LEVELS

STATIC_DIR = Path(__file__).parent / "static"
VALID_MODES = {"photo", "same_page", "typed"}
VALID_LANGUAGES = {"English", "Hindi", "Hinglish"}

app = FastAPI(title="Galti Finder")


# --- fake AI mode (BUILD_PLAN "Phase 4 addendum") ---------------------------
# GALTI_FAKE_LLM=1 swaps every real Gemini call for a canned, deterministic
# response (app/devtools/fake_llm.py) so the frontend can be built and clicked
# through at ZERO quota. This never runs unless that env var is explicitly set.
FAKE_AI = os.environ.get("GALTI_FAKE_LLM") == "1"
if FAKE_AI:
    from .devtools.fake_llm import install_fake_llm

    install_fake_llm()
    logging.getLogger("galti.llm").warning(
        "FAKE AI MODE: GALTI_FAKE_LLM=1 - every AI call is a canned response, no Gemini calls will be made."
    )


# --- error handling ----------------------------------------------------------

@app.exception_handler(ValueError)
async def _bad_request(request, exc: ValueError):
    return JSONResponse(status_code=400, content={"detail": str(exc)})


@app.exception_handler(service.SessionNotFound)
async def _not_found(request, exc: service.SessionNotFound):
    return JSONResponse(status_code=404, content={"detail": "Session not found."})


# LLMError is registered lazily (imported here, not at module scope) so that
# main.py still loads even if the google-genai SDK did not import cleanly.
from .llm.client import LLMError  # noqa: E402


@app.exception_handler(LLMError)
async def _llm_unavailable(request, exc: LLMError):
    return JSONResponse(status_code=502,
                        content={"detail": "The AI service is busy or unavailable. Please try again in a moment."})


# --- shared response shaping ---------------------------------------------------

def _image_payload(image: TaggedImage) -> dict:
    url = "data:image/jpeg;base64," + base64.b64encode(image.jpeg).decode("ascii")
    return {"id": image.id, "role": image.role, "page": image.page,
           "width": image.width, "height": image.height, "url": url}


def _line_payload(line, with_sympy_ok: bool) -> dict:
    payload = {"index": line.index, "written": line.written, "kind": line.kind,
              "image_id": line.image_id, "box_2d": line.box_2d}
    if with_sympy_ok:
        payload["sympy_ok"] = line.sympy_ok
    return payload


# A ✗ mark (or even a ✓) would give the broken line away during the spot
# stage, so every line's sympy_ok is nulled out rather than omitted.
SPOT_LOCATION = {"mode": "spot", "line": None, "image_id": None, "box_2d": None,
                 "source": "none", "confident": False}


def _hidden_line_payload(line) -> dict:
    payload = _line_payload(line, with_sympy_ok=True)
    payload["sympy_ok"] = None
    return payload


def _last_student_item(state):
    for item in reversed(state.history):
        if item.role == "student":
            return item
    return None


# --- request bodies ------------------------------------------------------------

class ConfirmLine(BaseModel):
    index: int
    written: str


class ConfirmRequest(BaseModel):
    session_id: str
    question_text: Optional[str] = None
    lines: List[ConfirmLine] = []


class TurnRequest(BaseModel):
    session_id: str
    message: str


class SpotRequest(BaseModel):
    session_id: str
    line: Optional[int] = None


# --- routes ----------------------------------------------------------------------

@app.post("/api/upload")
async def api_upload(
    question_mode: str = Form(...),
    language: str = Form("English"),
    student_question: Optional[str] = Form(None),
    question_text: Optional[str] = Form(None),
    question_photo: Optional[UploadFile] = File(None),
    working_photos: List[UploadFile] = File(...),
):
    if question_mode not in VALID_MODES:
        raise ValueError(f"Unknown question_mode '{question_mode}'.")
    if language not in VALID_LANGUAGES:
        language = "English"

    photo_bytes = await question_photo.read() if question_photo else None
    working_bytes = [await f.read() for f in working_photos]

    state = service.upload(question_mode, language, photo_bytes, question_text, working_bytes, student_question)

    return {
        "session_id": state.id,
        "question": {"text": state.transcript.question_text, "source": state.transcript.question_source,
                    "has_diagram": state.transcript.has_diagram},
        "images": [_image_payload(img) for img in state.images],
        "lines": [_line_payload(line, with_sympy_ok=False) for line in state.transcript.lines],
    }


@app.post("/api/confirm")
async def api_confirm(body: ConfirmRequest):
    edited_lines = {line.index: line.written for line in body.lines}
    state = service.confirm(body.session_id, body.question_text, edited_lines)

    opening = state.history[-1].text if state.history else ""
    level = LEVELS[state.ladder_level]
    is_spot = state.phase == "spot"
    lines = [_hidden_line_payload(line) if is_spot else _line_payload(line, with_sympy_ok=True)
            for line in state.transcript.lines]
    location = SPOT_LOCATION if is_spot else (state.location.model_dump() if state.location else None)

    return {
        "lines": lines,
        "location": location,
        "phase": state.phase,
        "level": state.ladder_level,
        "level_name": level.name,
        "message": opening,
        "spot": is_spot,
    }


def _done_takeaway(state):
    """The done card's rule to remember: the tutor's translated version if it gave one."""
    if state.phase != "done":
        return None
    if state.takeaway_display:
        return state.takeaway_display
    if state.language != "English":
        return None  # the stored rule is in English; the card shows the tutor's last message instead
    return state.diagnosis.takeaway if state.diagnosis else None


@app.post("/api/turn")
async def api_turn(body: TurnRequest):
    state, tutor_item = service.turn(body.session_id, body.message)
    student_item = _last_student_item(state)
    level = LEVELS[state.ladder_level]

    return {
        "message": tutor_item.text,
        "phase": state.phase,
        "level": state.ladder_level,
        "level_name": level.name,
        "label": student_item.label if student_item else None,
        "verified": student_item.verified if student_item else None,
        "done": state.phase == "done",
        "takeaway": _done_takeaway(state),
    }


@app.post("/api/spot")
async def api_spot(body: SpotRequest):
    state, tutor_item, result = service.spot(body.session_id, body.line)
    level = LEVELS[state.ladder_level]
    revealed = result in ("found", "revealed")

    return {
        "message": tutor_item.text,
        "phase": state.phase,
        "level": state.ladder_level,
        "level_name": level.name,
        "spot_result": result,
        "attempts": state.spot_attempts,
        "location": state.location.model_dump() if revealed and state.location else None,
        "lines": ([_line_payload(line, with_sympy_ok=True) for line in state.transcript.lines]
                 if revealed else None),
    }


@app.get("/api/mode")
async def api_mode():
    """Lets the page warn when it's showing canned sample data instead of reading photos."""
    return {"fake_ai": FAKE_AI}


@app.get("/api/session/{session_id}/teacher")
async def api_teacher_view(session_id: str):
    return service.teacher_view(session_id)


# Mounted last: API routes above take priority over the catch-all static files.
STATIC_DIR.mkdir(exist_ok=True)
app.mount("/", StaticFiles(directory=STATIC_DIR, html=True), name="static")
