# Build Plan: Phases 2–4

This is the execution spec for the remaining build. `docs/HLD.md` is the design; this file is the exact work order. Each phase is implemented by an agent and reviewed before the next phase starts.

## Ground rules (all phases)

1. **Python 3.9.** No `X | Y` type unions, no `match`, no `list[int]` generics at runtime. Use `typing.Optional`, `List`, `Dict`, `Tuple`, `Literal`.
2. **Match the existing code style** in `app/` (phase 1): short module docstring explaining *why*, small functions, comments only where something is non-obvious, Pydantic models in `app/models.py`.
3. **Only `app/llm/client.py` talks to Gemini.** Every AI call goes through `generate_json(task, variables, images=None, light=False)`. Prompts live in `app/llm/prompts/<task>.txt` and use `$placeholders` (string.Template). Literal `$` in a prompt must be written `$$`.
4. **No-AI modules stay pure:** `verify/`, `pipeline/locator.py`, `tutor/ladder.py`, `tutor/state_machine.py`, `tutor/leak_guard.py` must not import `app.llm`. Each gets pytest unit tests.
5. **Never print, log, or commit `.env` or the API key. Do not run `git commit`.** Do not modify `.gitignore`, `.env`, `.env.example` unless the phase says so.
6. **Rate limits:** the Gemini free tier is slow (~15–20 s per image call) and rate-limited. Run live tests sequentially, never in parallel loops. Use `-W ignore -u` with python to keep output readable.
7. Run everything with the venv: `.venv/bin/python`, `.venv/bin/python -m pytest -q tests`.
8. Existing tests (`tests/test_sympy_checker.py`) must keep passing.
9. Student-facing text must never contain the final answer. This is the core product rule.

### Existing phase-1 API (do not break)

- `app/config.py` → `settings.model`, `settings.light_model`, `settings.max_working_pages`, …
- `app/models.py` → `LineKind`, `QuestionMode`, `TaggedImage`, `Line`, `Transcript`
- `app/image_prep.py` → `prepare_images(question_photo, working_photos) -> List[TaggedImage]`, `ImageError`
- `app/llm/client.py` → `generate_json(...)`, `LLMError`
- `app/pipeline/transcriber.py` → `transcribe(images, mode, typed_question=None) -> Transcript`, `TranscriptionError`
- `app/verify/sympy_checker.py` → `parse(text)`, `follows(prev, prev_kind, cur, cur_kind)`, `check_lines(question_spec, line_specs)`, `check_arithmetic(obj)`, `is_solved_form(obj)`
- `scripts/try_transcribe.py`, `scripts/make_synthetic_samples.py`, `samples/synthetic/*`

---

## Phase 2: Finding the error

### 2.1 `app/models.py`: add

```python
UnderstandingType = Literal["careless", "misinterpret", "right_idea", "imprecise", "guess", "none"]

class Reference(BaseModel):
    steps: List[str]                     # numbered reference solution, plain text
    final_answer: str                    # human-readable, e.g. "x = 1/2, x = 3"
    final_sympy: Optional[str] = None    # SymPy syntax, same conventions as transcribe.txt
    final_kind: LineKind = "equation"
    answer_forms: List[str] = []         # short strings the leak guard searches for

class Diagnosis(BaseModel):
    first_error_line: int                # 1-based line index, or -1 when no error
    error_description: str = ""          # one line, about the student's step (never the final answer)
    correct_so_far: str = ""             # what the student did right before the error
    understanding_type: UnderstandingType = "none"
    confidence: Literal["high", "medium", "low"] = "medium"
    corrected_step: Optional[str] = None # PRIVATE: what the broken line should be; only shown at ladder level 4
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
```

### 2.2 `app/llm/prompts/solve.txt` + `app/pipeline/solver.py`

**Prompt variables:** `$question`, `$diagram_note` (either "A figure is attached as an image: <description>" or "There is no figure.").

**Prompt content requirements:**
- Role: an expert Class 10 (CBSE) maths teacher solving the question from scratch, the way a model answer in a CBSE marking scheme would. Use standard Class 10 methods (e.g. factorisation if asked, not the quadratic formula).
- Solve step by step; double-check arithmetic.
- Output JSON exactly:
  `{"steps": ["...", ...], "final_answer": "...", "final_sympy": "... or null", "final_kind": "equation|system|expression|arithmetic|reasoning", "answer_forms": ["..."]}`
- SymPy conventions identical to transcribe.txt (Eq, explicit `*`, `**`, lists for alternatives/systems, degrees→radians).
- `answer_forms`: 2–8 short strings a tutor message might contain if it leaked the answer, written without spaces where natural: e.g. `["x=1/2", "x=0.5", "x=3", "1/2and3"]`. Include the variable name for equations. For a pure numeric answer include the number with units variants (`"154cm2"`, `"154"`). For proofs, use `[]`.

**`solve(transcript: Transcript, images: List[TaggedImage]) -> Reference`**
- Attach the question image when `transcript.has_diagram`: image `q` in photo mode, `w1` in same_page mode, none in typed mode.
- Validate/coerce the JSON into `Reference` (unknown `final_kind` → `"reasoning"`; missing lists → `[]`).
- **Must not receive the student's lines** (blind solve; see HLD).

### 2.3 `app/llm/prompts/diagnose.txt` + `app/pipeline/diagnoser.py`

**Prompt variables:** `$question`, `$diagram_note`, `$reference` (numbered reference steps + final answer), `$lines` (numbered student lines: `3. 2x(x - 3) + 1(x - 3) = 0`), `$resympy_indices` (comma-separated line indices whose SymPy must be regenerated, or "none"), `$question_resympy` ("yes"/"no").

**Prompt content requirements (from the research; keep these explicit):**
- Review the student's lines **in order, one by one**, comparing against the reference *method-independently*: a different valid method is fine; skipping an obvious step is fine.
- A line is wrong if it is mathematically invalid, does not follow from the previous lines, misreads the question, uses a wrong formula, or contains a calculation slip.
- **Do not assume the work is correct** (vision models are biased to believe student work), **and do not invent errors** in correct work. Return `-1` if every line is correct.
- Return only the **earliest** wrong line.
- `error_description`: one sentence, specific (e.g. "When taking −1 out of −x + 3, wrote +1(x − 3), so the sign of the second bracket's factor is wrong"), never mentions the final answer.
- `correct_so_far`: one short sentence praising specific correct work before the error (or the approach if the error is on line 1).
- `understanding_type`: careless (a slip they'd likely catch), misinterpret (misread the question), right_idea (right method, flawed execution), imprecise (sloppy notation/incomplete), guess (no real method), none (no error).
- `corrected_step`: what the broken line should have been, in the student's own notation and method. `corrected_step_sympy` likewise.
- `takeaway`: one sentence, a general rule (e.g. "Taking −1 out of a bracket flips the sign of every term inside.").
- `resympy`: for each index in `$resympy_indices`, `{"index": n, "sympy": "...", "kind": "..."}` following transcribe.txt rules; and if `$question_resympy` is yes, `question_sympy` + `question_kind`.
- Output JSON exactly:
  `{"first_error_line": 2, "error_description": "...", "correct_so_far": "...", "understanding_type": "...", "confidence": "high|medium|low", "corrected_step": "...", "corrected_step_sympy": "...", "takeaway": "...", "resympy": [...], "question_sympy": null, "question_kind": null}`

**`diagnose(transcript, reference, images, edited_indices: Set[int] = set(), question_edited: bool = False) -> Tuple[Diagnosis, Transcript]`**
- Text-only call (no images), except attach the question figure image when `has_diagram`, as in solve.
- Apply `resympy` results to a **copy** of the transcript (update `sympy`/`kind` of edited lines; `question_sympy`/`question_kind` if requested). Kinds validated as in transcriber. Return `(Diagnosis, updated_transcript)`.
- Coerce `first_error_line`: if not an int in `1..len(lines)` → `-1`. Unknown enums → defaults.

### 2.4 `app/pipeline/locator.py` (pure)

`locate(transcript: Transcript, statuses: List[Optional[bool]], diagnosis: Diagnosis) -> ErrorLocation`

Let `sympy_idx` = 1-based index of the first `False` in statuses (or None). Let `ai_idx` = `diagnosis.first_error_line` if ≥ 1 else None. `status(i)` = `statuses[i-1]`.

| # | Condition | Result |
|---|---|---|
| 1 | `sympy_idx is None and ai_idx is None` | `mode="no_error"`, `source="none"`, `line=None`, `confident = diagnosis.confidence != "low"` |
| 2 | `sympy_idx == ai_idx` | line = that, `source="agree"`, `confident=True`, `mode="tutor"` |
| 3 | `sympy_idx` set, `ai_idx` set, `ai_idx < sympy_idx`, `status(ai_idx) is not True` | AI found an earlier error on a line SymPy couldn't check: line = `ai_idx`, `source="ai"`, `confident = diagnosis.confidence == "high"`, `mode = "tutor" if confident else "ask_to_explain"` |
| 4 | `sympy_idx` set, `ai_idx` set, otherwise (AI later, or AI earlier on a SymPy-verified line) | line = `sympy_idx`, `source="sympy"`, `confident=True`, `mode="tutor"` |
| 5 | `sympy_idx` set, `ai_idx is None` (AI says no error) | Conflict: line = `sympy_idx`, `source="sympy"`, `confident=False`, `mode="ask_to_explain"` |
| 6 | `sympy_idx is None`, `ai_idx` set, `status(ai_idx) is True` | AI flags a line SymPy verified: line = `ai_idx`, `source="ai"`, `confident=False`, `mode="ask_to_explain"` |
| 7 | `sympy_idx is None`, `ai_idx` set, status None | line = `ai_idx`, `source="ai"`, `confident = diagnosis.confidence == "high"`, `mode = "tutor" if confident else "ask_to_explain"` |

Copy `image_id` and `box_2d` from the chosen line.

**Tests:** `tests/test_locator.py`, one test per row (7+ tests), with hand-built `Transcript`/`Diagnosis`.

### 2.5 `app/pipeline/analyse.py`

```python
def run_checks(transcript) -> Tuple[List[Optional[bool]], Transcript]   # check_lines + fill sympy_ok on a copy
def analyse(transcript, images, reference: Optional[Reference] = None,
            edited_indices: Set[int] = set(), question_edited: bool = False) -> Analysis
```
`analyse` order: reference = given or `solve(...)` (re-solve if `question_edited`) → `diagnose(...)` (which may update SymPy of edited lines) → `run_checks` on the **updated** transcript → `locate` → `Analysis`.

### 2.6 More synthetic samples

Extend `scripts/make_synthetic_samples.py` with:
- `area_arithmetic` (photo mode): "Find the area of a circle of radius 7 cm (use π = 22/7)." Working: `Area = πr²`, `= 22/7 × 7 × 7`, `= 22 × 14`, `= 308 cm²`. The slip is at line 3 (should be 22 × 7 = 154). Make line 2 and 3 `arithmetic`-style lines.
- `ap_correct` (same_page mode): "Q. Find the 10th term of the AP 2, 7, 12, ..." working: `a = 2, d = 5`, `a₁₀ = a + 9d`, `= 2 + 9 × 5`, `= 47`. **Fully correct** (expected −1).
- `heights_ratio` (photo mode, question has a described figure in text only): "A tower stands vertically on the ground. From a point 30 m from the foot of the tower, the angle of elevation of the top is 30°. Find the height of the tower." Working: `tan 30° = 30/h`, `1/√3 = 30/h`, `h = 30√3 m`. Error at line 1 (ratio inverted: should be h/30).
Regenerate all samples.

### 2.7 `scripts/try_analyse.py`

Same CLI as `try_transcribe.py`. Runs transcribe → analyse, prints the transcript with ✓/✗/? per line, the reference final answer, the diagnosis fields, the location, and timings per stage. Draws only the chosen error line's box in red (thicker), others light grey, into `out/`.

### 2.8 `eval/cases.json` + `eval/run_eval.py`

`cases.json`: a list of
```json
{"id": "quadratic", "mode": "photo", "question_image": "samples/synthetic/quadratic_question.jpg",
 "typed_question": null, "working_images": ["samples/synthetic/quadratic_w1.jpg"],
 "expected_line": 2, "expected_error": "sign of -1 when taking common factor", "source": "synthetic"}
```
Seed it with all 6 synthetic samples (expected lines: quadratic 2, identity_same_page 2, linear_two_pages 2 (typed mode, typed text "Solve the pair of equations: 2x + y = 5 and x - y = 1"), area_arithmetic 3, ap_correct −1, heights_ratio 1).

`run_eval.py [--only ID ...] [--sleep 5]`: for each case runs transcribe → analyse, sleeping between cases; catches per-case exceptions (records them, continues). Prints a table and writes `eval/results.md` with: per-case row (id, expected, predicted line, location mode/source, SymPy-flagged line, AI line, seconds, ✓/✗) and summary metrics: exact-line accuracy over all cases, accuracy on error cases, false-alarm rate on −1 cases, SymPy–AI agreement rate (cases where both gave a verdict), mean seconds per case.

### Phase 2 acceptance

1. `pytest -q tests` passes (old + new).
2. `try_analyse.py` on `quadratic` (photo), `identity_same_page` (same_page) and the typed two-page linear case each report the correct line with `mode="tutor"`.
3. `run_eval.py` completes on all 6 cases and writes `eval/results.md`. Target ≥ 5/6 correct; report honestly whatever the result is, and explain each miss.

---

## Phase 3: Tutor loop + API

### 3.1 `app/models.py`: add

```python
Label = Literal["correct", "incorrect", "confused", "question", "off_topic", "wants_answer"]
Phase = Literal["awaiting_confirm", "fix_line", "finish", "explain", "done"]
Language = Literal["English", "Hindi", "Hinglish"]

class Assessment(BaseModel):
    label: Label
    student_math_sympy: Optional[str] = None
    student_math_kind: LineKind = "reasoning"
    note: str = ""

class Directive(BaseModel):
    level: int
    phase: Phase
    situation: str                 # key into SITUATIONS (state_machine.py)
    allow_corrected_step: bool = False

class Plan(BaseModel):
    error_type: str = ""
    strategy: str = ""
    intention: str = ""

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
    history: List[HistoryItem] = []
    llm_calls: int = 0
```

### 3.2 `app/tutor/ladder.py` (pure)

`Level` dataclass `(level, name, move, instruction)`; `LEVELS` (index = level); `MAX_LEVEL = 4`.

| Level | Name | Move | Instruction to the responder |
|---|---|---|---|
| 0 | Point | Probing | Point at line {n} (it is circled on their page). Ask them to compare it with the line before, or to check it by reversing the step (e.g. multiply the bracket back out). Do not say what the mistake is. |
| 1 | Why | Focus | Ask ONE question about the specific rule or concept involved in line {n}, so that answering it reveals the mistake. Do not state the rule. |
| 2 | Parallel example | Probing | Show a tiny worked example of the SAME concept with different, simpler numbers (not from their question), then ask them to do the same to their line {n}. |
| 3 | What | Focus | Tell them exactly which operation to perform on line {n-1} to get a correct line {n} (e.g. "take −1 out of −x + 3"), but not the resulting line. |
| 4 | Fix the step | Telling | Show the corrected line {n} (given below), explain in one sentence why it is correct, then ask them to carry on to the end themselves. |

### 3.3 `app/tutor/state_machine.py` (pure)

`SITUATIONS: Dict[str, str]`: instruction text per situation key:
- `opening`: first message. Start by naming what they did right (correct_so_far), then apply the current level.
- `ask_to_explain`: first message when the location is uncertain. Praise briefly, then ask them to explain how they got from line {n-1} to line {n}. Do not claim there is an error.
- `no_error`: first message when everything is correct. Praise specifically, then ask them to explain the key step in their own words.
- `still_wrong`: their attempt is still not right. Say so kindly without discouraging, then apply the (now higher) level.
- `confused`: they say they don't understand. Reassure, use simpler words, apply the (now higher) level.
- `answer_question`: they asked a question. Answer it briefly (without giving the answer or the corrected line unless allowed), then return to line {n}.
- `redirect`: off-topic. Gently bring them back to line {n}.
- `wants_answer`: they asked for the answer. Kindly refuse to give the final answer; explain they're close; apply the current level.
- `fixed`: they fixed line {n}. Confirm briefly and specifically, then ask them to finish the problem from their corrected line on their own.
- `finish_wrong`: in the finishing phase their answer is not right yet. Encourage them to recheck their steps after the corrected line. Do not reveal the answer.
- `solved`: they reached the correct final answer. Celebrate briefly, then state the takeaway as "Remember: ...". No question.
- `explained`: after a no_error explanation. Thank them and confirm their understanding. No question.

`start(location) -> Tuple[Phase, int, Directive]`:
- `no_error` → phase `explain`, level 0, situation `no_error`
- `ask_to_explain` → phase `fix_line`, level 0, situation `ask_to_explain`
- `tutor` → phase `fix_line`, level 0, situation `opening`

`next_turn(phase, level, stuck_count, assessment, verified: Optional[bool]) -> Tuple[Phase, int, int, Directive]` returns `(new_phase, new_level, new_stuck, directive)`:
- **Verified overrides the label:** if `verified is True` → treat as `correct`; if `verified is False` and label in (`correct`, `incorrect`) → treat as `incorrect`.
- Phase `fix_line`:
  - correct → phase `finish`, situation `fixed`
  - incorrect → level+1 (cap MAX), stuck+1, `still_wrong`
  - confused → level+1 (cap), stuck+1, `confused`
  - question → same level, `answer_question`
  - off_topic → same level, `redirect`
  - wants_answer → level+1 (cap), `wants_answer`
- Phase `finish`:
  - correct (final verified, or labelled correct when verification is None) → phase `done`, `solved`
  - incorrect/confused → same level, stuck+1, `finish_wrong`
  - question → `answer_question`; off_topic → `redirect`; wants_answer → `wants_answer`
- Phase `explain`: any label → phase `done`, `explained`
- Phase `done`: situation `solved` (or `explained`), no change.
- `allow_corrected_step = (new_level == MAX_LEVEL)` in `fix_line`; `True` in `finish`/`done` (the corrected line is already known by then).

**Tests:** `tests/test_state_machine.py` covering every transition above, the cap at 4, verified overriding labels both ways, and `allow_corrected_step`.

### 3.4 `app/llm/prompts/assess.txt` + `app/tutor/assessor.py`

Light model (`light=True`), text only. Variables: `$question`, `$error_line` (`"line 2: 2x(x - 3) + 1(x - 3) = 0"`), `$error_description`, `$goal` (fix_line: "rewrite line N correctly"; finish: "reach the correct final answer"; explain: "explain their working"), `$last_tutor`, `$student`.
Labels defined precisely in the prompt; the student may write Hindi/Hinglish. If the student's message contains a maths line, return it in SymPy syntax (transcribe.txt conventions) with its kind; else null/"reasoning".
Output: `{"label": "...", "student_math_sympy": "... or null", "student_math_kind": "...", "note": "short phrase on what they think"}`.
`assess(state, message) -> Assessment` (coerce unknown labels → `confused`).

### 3.5 Verification helpers: add to `app/tutor/verification.py` (pure, uses sympy_checker)

- `verify_fix(state, assessment) -> Optional[bool]`: reference = the last line **before** the error line that has SymPy and kind not in (arithmetic, reasoning); if none, the question SymPy/kind. Student = parsed `student_math_sympy`. If either is None → None. If the student's line is structurally identical to the reference line (`sympy.srepr` equal) → None (they just copied the previous line). Else `follows(reference, ref_kind, student, student_kind)`. If the error line is an `arithmetic` line, use `check_arithmetic(student)` instead.
- `verify_final(state, assessment) -> Optional[bool]`: needs `reference.final_sympy`. If the student's maths is in solved form (`is_solved_form`) → equivalence with the reference final via `follows(final, final_kind, student, student_kind)`; for arithmetic finals compare numerically via `check_arithmetic([final, student])`. Not in solved form → None.

**Tests** in `tests/test_verification.py` (hand-built state objects).

### 3.6 `app/llm/prompts/reply.txt` + `app/tutor/responder.py`

Main model. Images: the working images, plus the question image if `has_diagram`.
Variables: `$language`, `$question`, `$lines` (numbered, with ✓/✗/? from sympy_ok), `$error_line_no`, `$error_line`, `$error_description`, `$correct_so_far`, `$corrected_step` (the real corrected step if `allow_corrected_step`, else the literal text "(hidden: you must not reveal it)"), `$takeaway`, `$level_name`, `$level_instruction` (with {n} and {n-1} substituted), `$situation_instruction`, `$history` (last 6 turns, `Tutor: ...` / `Student: ...`), `$student_message` (or "(none: this is your opening message)"), `$student_question` (initial "what's confusing you?" text or "none"), `$extra` (empty, or the leak-guard retry note).
Prompt rules (write them explicitly):
- Plan first: fill `plan.error_type`, `plan.strategy` (one of: explain a concept, ask a question, provide a hint, provide a worked example, provide a minor correction, provide a similar problem, simplify the question, affirm, encourage), `plan.intention` (e.g. hint at the mistake, correct the mistake, diagnose, support thinking, signal solved).
- Message: at most 3 short sentences (≤ 60 words), warm and specific, refer to "line N" and quote their own working, end with exactly one question unless the situation says no question.
- Never state the final answer. Never do steps after line N. Never show the corrected line unless it is given (not hidden).
- Write the message in $language: English; Hindi in Devanagari script; Hinglish = Hindi in Roman script mixed with English, as Indian students text. Keep maths notation standard. Wrap maths in `$...$` (rendered by KaTeX).
- Output: `{"plan": {"error_type": "...", "strategy": "...", "intention": "..."}, "message": "..."}`.

`respond(state, directive, student_message: Optional[str], extra: str = "") -> TutorReply`.

### 3.7 `app/tutor/leak_guard.py` (pure)

- `normalise(text)`: lowercase; replace `−` (U+2212) with `-`, `×` with `*`, `÷` with `/`; strip `$`, spaces, backslashes, and `{}`.
- `find_leak(message, reference, diagnosis, allow_corrected_step, phase) -> Optional[str]`: returns the leaked string or None. Skip entirely when phase is `done` or the directive situation is `solved`/`explained`. For each `answer_form`: normalise; skip forms with ≤ 2 characters that are pure digits (too many false hits like "line 3"); otherwise substring match. If not `allow_corrected_step` and `diagnosis.corrected_step` normalises to ≥ 5 chars, substring match on it too.
- `FALLBACK: Dict[Language, str]`: a safe generic nudge per language with `{n}` placeholder, e.g. English "Take another careful look at line {n}. What changes between line {n-1} and line {n}?"

**Tests:** `tests/test_leak_guard.py` (leak detected, short-digit skip, corrected step only when not allowed, unicode minus, phase done skip).

### 3.8 `app/session/store.py`

In-memory `Dict[str, SessionState]` guarded by `threading.Lock`; `create(state)`, `get(id) -> Optional[SessionState]`, `save(state)`. Also a separate in-memory dict of background solve futures: `set_solve_future(id, future)`, `pop_solve_future(id)`.

### 3.9 `app/service.py`: orchestration (keeps main.py thin)

A module-level `ThreadPoolExecutor(max_workers=4)`.
- `upload(question_mode, language, question_photo, question_text, working_photos, student_question) -> SessionState`: `prepare_images` → `transcribe` (llm_calls += 1) → create session (phase `awaiting_confirm`) → **submit `solve(transcript, images)` to the executor** and store the future (llm_calls += 1).
- `confirm(session_id, question_text, edited_lines: Dict[int, str]) -> SessionState`: apply edits (an edit = written text differs after strip) to the transcript; `question_edited` if the question text changed. Reference = future result unless `question_edited` (then None, so `analyse` re-solves; llm_calls += 1). On a future exception, also fall back to re-solving. `analyse(...)` (llm_calls += 1 for diagnose). Store reference/diagnosis/location/transcript; `start(location)` → phase, level; `respond(...)` opening (llm_calls += 1) → leak guard (see turn) → append tutor HistoryItem.
- `turn(session_id, message) -> Tuple[SessionState, HistoryItem]`: reject if phase is `awaiting_confirm`. If `done`, return a short closing message without AI calls. Else: append student item; `assess` (+1); verified = `verify_fix` in fix_line / `verify_final` in finish / None otherwise; `next_turn`; store label/verified on the student item; `respond` (+1); `find_leak` → if leaked, `respond` again with `extra` = "Your previous draft revealed '<leak>'. Rewrite it without revealing that." (+1); if still leaking, use the language `FALLBACK`. Append the tutor item with level and plan. Save state.
- `teacher_view(session_id) -> dict`: see API.

### 3.10 `app/main.py`: FastAPI routes

- `POST /api/upload`: multipart form: `question_mode` (photo|same_page|typed), `language` (English|Hindi|Hinglish, default English), `student_question` (optional), `question_text` (optional), `question_photo` (optional file), `working_photos` (1–3 files). Response:
  ```json
  {"session_id": "...",
   "question": {"text": "...", "source": "photo", "has_diagram": false},
   "images": [{"id": "q", "role": "question", "page": null, "width": 1200, "height": 300, "url": "data:image/jpeg;base64,..."}],
   "lines": [{"index": 1, "written": "...", "kind": "equation", "image_id": "w1", "box_2d": [..]}]}
  ```
- `POST /api/confirm`: JSON `{"session_id": "...", "question_text": "...", "lines": [{"index": 1, "written": "..."}]}`. Response:
  ```json
  {"lines": [{"index": 1, "written": "...", "kind": "...", "image_id": "w1", "box_2d": [..], "sympy_ok": true}],
   "location": {"line": 2, "image_id": "w1", "box_2d": [..], "mode": "tutor", "source": "agree", "confident": true},
   "phase": "fix_line", "level": 0, "level_name": "Point", "message": "..."}
  ```
- `POST /api/turn`: JSON `{"session_id": "...", "message": "..."}` → `{"message": "...", "phase": "...", "level": 1, "level_name": "Why", "label": "incorrect", "verified": false, "done": false}`
- `GET /api/session/{id}/teacher` →
  ```json
  {"question": {...}, "lines": [{"index", "written", "sympy", "kind", "sympy_ok"}],
   "reference": {"final_answer": "...", "steps": [...]},
   "diagnosis": {...all fields...}, "location": {...},
   "phase": "...", "level": 2, "stuck_count": 1, "llm_calls": 9,
   "history": [{"role", "text", "label", "level", "verified", "plan"}]}
  ```
- Errors: `ImageError`/`TranscriptionError`/`ValueError` → 400 `{"detail": msg}`; `LLMError` → 502 `{"detail": "The AI service is busy or unavailable. Please try again in a moment."}`; unknown session → 404.
- Serve `app/static/` at `/` with `StaticFiles(html=True)` mounted **after** the API routes. Create a minimal placeholder `app/static/index.html` if none exists (phase 4 replaces it).
- Run: `.venv/bin/uvicorn app.main:app --reload --port 8000`.

### 3.11 `scripts/sim_chat.py`

Drives `app.service` directly (no server). Same input args as try_transcribe plus `--language` and `--script "msg1|msg2|..."`. Prints the opening message, then for each scripted message (or interactive stdin input if no `--script`) prints student → tutor with `[phase, level name, label, verified]`. Stops at phase `done`. At the end, prints whether any tutor message contained a normalised answer form (should be "no leaks").

### Phase 3 acceptance

1. `pytest -q tests` passes (all modules).
2. Quick student on `quadratic`:
   `--script "oh wait it should be -1(x-3), so 2x(x-3) - 1(x-3) = 0|(2x-1)(x-3)=0 so x = 1/2 or x = 3"` → reaches `done` in 2 turns.
3. Confused student on `quadratic`:
   `--script "I checked it, it looks fine|is it (x+3)?|I don't get it, just tell me the answer|2x(x-3) - 1(x-3) = 0|x = 1/2 and x = 3"` → ladder climbs to ≥ 3 before the fix, the wants_answer turn refuses, ends `done`, no leaks.
4. One Hinglish run of the quick script works (message in Roman-script Hinglish).
5. Server: `uvicorn` starts; a `curl` upload + confirm + turn round trip on a synthetic sample returns the documented shapes.

---

## Phase 4: Frontend (`app/static/index.html`, `styles.css`, `app.js`)

Plain HTML/CSS/JS, no build step, no framework. KaTeX from jsDelivr (`katex.min.css`, `katex.min.js`, `contrib/auto-render.min.js`) for `$...$` in chat. Must work on a phone width (≥ 360 px) and a laptop.

**Visual direction:** a notebook and a teacher's red pen. Warm off-white paper background (#faf8f2-ish), ink-blue text and primary buttons, red only for the "look here" box and the error line marker, green for verified lines. A clean sans for UI (system font stack) and a slightly handwritten accent for the tutor name is optional. Generous spacing, rounded cards, no gradients-everywhere AI look. Product name: **"Galti Finder"**, subtitle "Find where your thinking broke, then fix it yourself." (Galti = mistake.)

**Screen 1: Upload**
- Question mode segmented control: **Photo of question** / **Question is on my page** / **Type it**. Show the matching input (file picker with preview / note / textarea).
- Working photos: up to 3 file inputs with thumbnails, "Add another page" button, remove buttons.
- **⟳ Rotate button on every photo preview** (question and working): rotates the preview 90° clockwise per press; on submit, the browser redraws each photo through a `<canvas>` with its rotation applied and uploads the rotated JPEG, so the server always receives upright images. Show a hint: "Turn each photo so the writing reads normally." Accept `image/*` (incl. HEIC); `capture="environment"` friendly.
- Language select (English / हिंदी Hindi / Hinglish).
- Optional "What's confusing you?" textarea.
- "Check my work" button → `POST /api/upload` with FormData. Client-side validation messages.
- While waiting: progress panel cycling messages every ~4 s: "Reading your handwriting…", "Separating the question from your working…", "Lining up each step…".

**Screen 2: Confirm**
- Title "Here's what I read. Is this what you wrote?"
- Left: the working image(s) with every line's box drawn faintly + its number (canvas overlay). Right: editable question textarea + one input per line, numbered. Hovering/focusing a line highlights its box.
- Explain: "Fix anything I misread. Don't fix your maths, I'm here to help with that!"
- "Looks right, check it" → `POST /api/confirm` with all lines. Progress messages: "Solving it myself first…", "Checking every step…", "Finding where it went wrong…".

**Screen 3: Tutor**
- Left/top: question text (and the question photo thumbnail if any, click to enlarge); working image(s) with a **red rounded box around the error line** on the right page, with a small red "Look here" tag; other lines get faint green ticks if `sympy_ok` true. If `mode == ask_to_explain`, use an amber box; if `no_error`, no red box and a green "All steps check out" badge. If the box is missing, highlight the line in a transcribed-lines list instead.
- Hint meter: 5 steps labelled Point · Why · Example · What · Fix, the current level filled. Animate the change (respect `prefers-reduced-motion`).
- Chat panel: tutor bubbles (rendered with KaTeX auto-render) and student bubbles; input + Send; Enter to send; disabled while waiting, with a typing indicator. When `done`, show a celebration card with the takeaway and a "Try another question" button that resets to screen 1.
- Teacher view toggle (top right, "Teacher view"): a slide-over panel that fetches `GET /api/session/{id}/teacher` and shows: per-line SymPy ✓/✗/? and kind, verdict source and confidence, diagnosis (error description, understanding type), current plan, the ladder history (level per turn with labels and verified flags), the reference final answer (labelled "hidden from student"), LLM call count. Refresh it after every turn while it's open.
- Errors from the API: show a friendly inline banner with the `detail` text and a retry option.

**Canvas overlay maths:** `box_2d = [ymin, xmin, ymax, xmax]` normalised 0–1000 relative to the served image. Draw on a `<canvas>` absolutely positioned over the `<img>`, sized to the image's rendered size; redraw on `resize` and on image `load`.

### Phase 4 acceptance

1. `node --check app/static/app.js` passes (if node is installed).
2. Server serves `/` and the three screens are reachable through a real run: upload a synthetic sample, confirm, exchange two turns, open the teacher view.
3. No console errors in the browser during the flow (check with the browser tools if available; otherwise state clearly that it was not checked).
4. Works at 375 px width (layout stacks vertically).

---

## Phase 2b: Fixes from review + real photos (do BEFORE Phase 3)

### Context
- The Gemini free tier allows only **20 requests/day per model** (quota resets on a rolling basis). Today's quota for the main model is used up. **No live Gemini calls in this work order.** Everything here is verified with unit tests and offline checks; live acceptance runs happen later.
- The user supplied 6 real photos in `question and answer/` (never commit that folder). 4 of them are **sideways**: the paper was turned while the phone was upright, so EXIF rotation does not fix them.

### 2b.1 Development response cache (`app/llm/client.py`)
- When env `LLM_CACHE=1` (default off), `generate_json` stores each successful parsed response at `.cache/llm/<sha256>.json`, where the hash covers: model name, rendered prompt text, `light` flag, and the sha256 of every image's bytes in order. On a later identical call it returns the cached dict without calling Gemini.
- Add `.cache/` and `question and answer/` to `.gitignore`. Add `LLM_CACHE=0` with a comment line to `.env.example` (do NOT touch `.env`).
- `eval/run_eval.py`, `scripts/try_*.py` and `scripts/sim_chat.py` (phase 3) enable it by default via `os.environ.setdefault("LLM_CACHE", "1")` before importing `app` modules. The web app (`app/main.py`) never enables it.
- Unit test with a monkeypatched fake client (no network): second identical call does not hit the client; a different prompt or image does.

### 2b.2 Orientation (no extra AI call)
- `transcribe.txt`: add a top-level output field `"rotations": {"<image id>": 0|90|180|270, ...}` = degrees **clockwise** each image must be rotated so its text reads upright, for every image provided. State clearly that `box_2d` values must be relative to the image **exactly as provided** (before any rotation).
- `app/models.py`: `Transcript.rotations: Dict[str, int] = {}`.
- `transcriber.py`: parse `rotations` (keep only image ids that exist and values in {0, 90, 180, 270}; else 0) into the transcript. Boxes stay in as-provided coordinates.
- `app/image_prep.py`: add pure functions
  - `rotate_box(box, degrees_cw) -> box` for normalised `[ymin, xmin, ymax, xmax]` (0–1000):
    - 90: `[xmin, 1000-ymax, xmax, 1000-ymin]`
    - 180: `[1000-ymax, 1000-xmax, 1000-ymin, 1000-xmin]`
    - 270: `[1000-xmax, ymin, 1000-xmin, ymax]`
  - `rotate_image(image: TaggedImage, degrees_cw) -> TaggedImage` (PIL `transpose` with ROTATE_270 for 90° cw, ROTATE_180, ROTATE_90 for 270° cw; re-encode JPEG; swap width/height for 90/270).
  - `orient(images, transcript, overrides: Optional[Dict[str, int]] = None) -> Tuple[List[TaggedImage], Transcript]`: applies `transcript.rotations` (or `overrides`, used later by a manual Rotate button) to images and to the boxes of lines on those images; returns the upright images and a transcript whose boxes match them and whose `rotations` are all reset to 0.
- Callers: `scripts/try_transcribe.py`, `scripts/try_analyse.py`, `eval/run_eval.py` call `orient` right after `transcribe`, then use the returned images for everything after (drawing, analyse). Phase 3 `service.upload` does the same.
- Tests `tests/test_orientation.py`: `rotate_box` for each angle (including that 4× 90° returns the original box, and that a box's centre maps correctly), `rotate_image` dimensions, and `orient` on a synthetic image with a known box (draw a black rectangle at a known box, rotate the image 90° ccw with PIL to simulate a sideways photo, give the transcript rotation 90 and the as-provided box, check the returned box covers the black rectangle in the returned image within 3%).

### 2b.3 Restatement rule fix (`transcribe.txt`)
Replace the `is_question_restatement` guidance with: true **only** for a line that copies the question's *statement* (typically starting with "Q.", "Question", "Solve", "Prove", "Find", "Evaluate", or the full question sentence). A line that begins the working is a step even if it repeats the question's maths: e.g. "LHS = (sin A + cos A)^2", or writing the expression to be evaluated as the first link of a chain. When unsure, it is a step (false).

### 2b.4 Real samples
- Create `samples/real/` with **downscaled copies** (longest side 1600 px, EXIF-transposed, JPEG quality 85) of the user's photos, named by content:
  - `q1_linear_same_page.jpg` ← `question and answer/qna not separate/IMG_5044.JPG` (Solve 3(x − 2) = 2x + 5; error: 3x − 2 instead of 3x − 6)
  - `q2_quadratic_question.jpg` ← `question and answer/qna separate/q1/IMG_5045.JPG`, `q2_quadratic_w1.jpg` ← `.../q1 answer/IMG_5046.JPG` (Solve 2x² = 6x; error: divides by x, loses x = 0)
  - `q3_ap_question.jpg` ← `.../q2/IMG_5047.JPG`, `q3_ap_w1.jpg` ← `.../q2 answer/IMG_5048.JPG` (sum of first 15 terms of AP 2, 5, 8; **fully correct**, 345)
  - `q4_trig_same_page.jpg` ← `question and answer/qna not separate/IMG_5049.JPG` (Evaluate 2 sin 30 + 3 tan 45 − cos 60; error: uses sin 30 = √3/2)
  - Do not rotate them to upright: the sideways ones must stay sideways (they test 2b.2).
  - Write the copies with a small script `scripts/import_real_samples.py` (re-runnable).
- `eval/cases.json`: add an optional field `expected_line_contains` (list of alternative substrings; a prediction is correct if the predicted line's `written` text, normalised by removing spaces and lowercasing, contains any normalised alternative). Use it for the real cases, because line numbering depends on which lines the transcriber treats as restatements:
  - real_q1: mode same_page, expected_line 1, contains `["3x-2"]`
  - real_q2: mode photo, expected_line 2, contains `["2x=6"]`
  - real_q3: mode photo, expected_line -1
  - real_q4: mode same_page, contains `["√3/2", "sqrt(3)/2", "√3"]` (expected_line: null)
  - Also add `expected_line_contains` to `identity_same_page`: `["sin^2a+cos^2a", "sin²a+cos²a"]`.
- `run_eval.py`: scoring uses `expected_line_contains` when present (and `-1` cases still mean "predicted no error"); add a `--source synthetic|real|all` filter (default all).

### Phase 2b acceptance (offline only)
1. `pytest -q tests` passes (all old + new tests).
2. `python scripts/import_real_samples.py` creates the 6 files; view them with the Read tool to confirm content and that sideways ones are still sideways.
3. `python -c "import app.pipeline.transcriber, app.image_prep, eval.run_eval"`-style import checks succeed; `eval/run_eval.py --help` works.
4. **No live Gemini calls.**

---

## Phase 3 note (quota)
Implement Phase 3 exactly as specified above, but **do not make live Gemini calls** unless the work order explicitly allows it. Verify with unit tests (state machine, verification, leak guard, store) and with FastAPI's `TestClient` using a **monkeypatched fake** for `app.llm.client.generate_json` that returns canned JSON per task name (`transcribe`, `solve`, `diagnose`, `assess`, `reply`), modelled on the real quadratic sample. Put that fake in `tests/fakes.py` and use it in `tests/test_api.py` to cover: upload → confirm → quick-student turns reaching `done`, confused turns climbing the ladder, a leaking reply triggering one regenerate and then the language fallback, 400 on bad input, 404 on unknown session. `scripts/sim_chat.py` must exist and work, but its live acceptance runs are deferred.

---

## Phase 2c: Model fallback chains (free tier, no billing)

### Why
The free tier gives each model its own small daily quota (~20 requests/day; confirmed for gemini-3.5-flash, which Google serves as gemini-3.6-flash). The user will not enable billing. So every AI task gets an **ordered chain of models**, each task starts on a different model so quotas drain in parallel, and the client falls back automatically.

Probe results (2026-12-04): working: gemini-3-flash-preview (2.3 s), gemini-3.5-flash-lite, gemini-3.1-flash-lite, gemini-3.1-flash-lite-preview, gemini-flash-lite-latest; gemini-3.5-flash = quota used today; gemini-3.7-flash = 503 overloaded; gemini-2.5-* = 404 for new users; pro models = 0/day.

### 2c.1 `app/config.py`
Replace `model` / `light_model` with chains (keep the dataclass style):
```python
HEAVY = ["gemini-3-flash-preview", "gemini-3.5-flash", "gemini-3.7-flash", "gemini-3.5-flash-lite"]
DEFAULT_CHAINS = {
    "transcribe": HEAVY,
    "diagnose":   HEAVY,
    "solve":      ["gemini-3.5-flash", "gemini-3-flash-preview", "gemini-3.7-flash", "gemini-3.5-flash-lite"],
    "assess":     ["gemini-3.1-flash-lite", "gemini-flash-lite-latest", "gemini-3.1-flash-lite-preview", "gemini-3.5-flash-lite"],
    "reply":      ["gemini-3.5-flash-lite", "gemini-3.1-flash-lite-preview", "gemini-flash-lite-latest", "gemini-3-flash-preview"],
}
```
- `settings.chains: Dict[str, List[str]]`. Each chain can be overridden by env `GEMINI_CHAIN_<TASK>` (comma-separated, e.g. `GEMINI_CHAIN_REPLY=gemini-3.1-flash-lite,gemini-3-flash-preview`).
- `settings.chain_for(task, light=False)`: the task's chain; unknown task → `assess` chain if `light` else `HEAVY`.
- `settings.call_timeout_s = 90`.
- Update `.env.example`: remove `GEMINI_MODEL` / `GEMINI_LIGHT_MODEL`, add a commented example of one `GEMINI_CHAIN_` override. Do NOT edit `.env`. Grep the repo for `settings.model` / `settings.light_model` / `GEMINI_MODEL` and update every use.

### 2c.2 `app/llm/client.py`
Keep the public signature `generate_json(task, variables, images=None, light=False) -> dict` (the `light` flag now only matters for unknown tasks). Keep the existing dev cache, but key it on the **task chain** (all model names joined) instead of the single model, so a cached answer is reused whichever model produced it.

Per call, walk `settings.chain_for(task, light)`:
- Skip models in the module-level `_unavailable: Dict[str, float]` (model → `time.monotonic()` until which to skip; `float("inf")` = permanently). Guard it with a `threading.Lock`.
- Classify `google.genai.errors.APIError` (use `exc.code`, `exc.status`, `exc.message`, and `exc.details` / the response JSON, defensively, since fields vary):
  - **429 daily quota** (any `quotaId` containing `PerDay`, or the message mentions "per day"): mark unavailable until now + `retryDelay` from the `RetryInfo` detail (e.g. `"2867s"`), default 3600 s; log a warning; **next model**.
  - **429 other** (per-minute): sleep `min(retryDelay or 5, 20)` seconds, retry the **same** model once; if it is still 429, treat it as unavailable for 60 s and go to the next model.
  - **503 / 500 / UNAVAILABLE / timeouts** (also `httpx`/`TimeoutError`-type exceptions): next model (mark unavailable for 60 s).
  - **404**, or a message containing "no longer available" / "not found": mark permanently unavailable; next model.
  - **any other 4xx**: raise `LLMError` immediately (it's our bug, falling back won't help).
  - `json.JSONDecodeError`: retry the same model once, then the next model.
- The genai client is created with `http_options=types.HttpOptions(timeout=settings.call_timeout_s * 1000)`.
- If every model fails: `LLMError(f"All models for '{task}' are unavailable right now ({reasons})")`.
- Log each fallback with `logging.getLogger("galti.llm").warning("<task>: <model> <reason>, trying <next>")`.

**Call log for the teacher view:** a `contextvars.ContextVar` holding an optional list. Provide
```python
@contextmanager
def record_calls() -> Iterator[List[dict]]: ...
```
Inside the context, each `generate_json` appends `{"task", "model", "seconds", "cached": bool, "fallbacks": [model names skipped or failed]}`. Outside a context nothing is recorded. (Phase 3/4 will use this in `service.py` and the teacher view; do not edit service.py yourself.)

### 2c.3 Tests: `tests/test_llm_fallback.py` (no network)
Monkeypatch `client._get_client` to return a fake whose `models.generate_content(model=..., ...)` behaves per a scripted dict model → list of outcomes (an exception to raise or a JSON string to return), and monkeypatch `time.sleep` to a no-op. Build realistic `errors.ClientError` / `errors.ServerError` instances (look at how google-genai constructs them: `ClientError(code, response_json, response=None)`), including a 429 body with `details` containing `quotaId: "GenerateRequestsPerDayPerProjectPerModel-FreeTier"` and a `RetryInfo` with `retryDelay: "2867s"`. Reset `_unavailable` between tests. Cover:
1. Daily 429 on the first model → answer comes from the second model; the first is now in `_unavailable`.
2. A second call skips the exhausted model without calling it (assert the fake was not called for it).
3. Per-minute 429 then success → same model retried, sleep called once.
4. 503 → next model.
5. 404 → next model, marked permanently.
6. 400 (other) → `LLMError` raised, no fallback.
7. Bad JSON then good JSON on the same model → succeeds without fallback.
8. All models fail → `LLMError` naming the task.
9. `record_calls()` captures the model that answered and the fallbacks; nothing recorded outside the context.
10. Cache: with `LLM_CACHE=1` and a tmp cache dir, a second identical call returns without touching the fake, even if the first answer came from a fallback model.

### Phase 2c acceptance
`pytest -q tests` fully passes. **No live calls.** Report the final default chains and anything in the error objects that didn't match the expected shape.

---

## Phase 3b: Review fixes + first live validation

### Part A: fixes (offline, with tests)
1. **Leak guard false positive** (`tutor/leak_guard.py`): an answer form the student already wrote themselves is not a leak (e.g. the real Q2 student wrote "x = 3", which is half of the correct answer x = 0, x = 3; the tutor quoting their own line must not trigger a leak). `find_leak` gets the transcript (or the list of the student's written lines plus their chat messages so far); skip any answer form whose normalised text appears in the normalised student text. Apply the same exclusion to the corrected step only if the student wrote it themselves. Update the call sites in `service.py`. Add tests: a form present in the student's own line is ignored; a form absent from their work is still caught.
2. **Mid-turn failure** (`service.turn`): do not append the student HistoryItem until the AI calls succeed (build it, append student + tutor items together at the end), so a retried turn doesn't duplicate the message. Test with the fake raising `LLMError` on `assess` once: history unchanged after the failure.
3. **Arithmetic fix verification** (`tutor/verification.verify_fix`): if the error line's kind is `arithmetic`, return `check_arithmetic(parse(student_math_sympy))` (None if unparseable) **before** looking for a reference line. Test.
4. **Call log in the teacher view**: `SessionState.calls: List[dict] = []`. In `service.upload/confirm/turn`, wrap the AI work in `with record_calls() as log:` and extend `state.calls` with the entries (task, model, seconds, cached, fallbacks), adding a `"stage"` key (`upload`, `confirm`, or `turn N`). The background solve runs in another thread, so the context var does not propagate there: run it via `contextvars.copy_context().run` won't help across the boundary either, so instead have the background job record its own log (wrap the solve inside the submitted function with `record_calls()` and return `(reference, log)`), and merge that log into `state.calls` at confirm time. Replace manual `llm_calls` counting with `llm_calls = number of entries with cached == False`. Teacher view returns `calls`. Update tests.
5. **Client robustness** (`llm/client.py`): (a) catch `httpx.TransportError` (covers connect errors and timeouts) as a `_ModelFailure("network error", now + 60)`; (b) classify as `not_found` only when `code == 404` or the message contains "no longer available" (not any "not found"). Tests for both.

### Part B: live validation (STRICT BUDGET)
Quota: about 20 requests/day per model. Run with `LLM_CACHE=1` (the scripts set it by default) so nothing is ever sent twice. Run these **in order, sequentially, once each**, and stop immediately and report if any run fails with an error other than a handled fallback:
1. `scripts/try_analyse.py --mode same_page samples/real/q1_linear_same_page.jpg` (sideways photo). Check: rotations detected, boxes land on the right lines in `out/` (view the image), error on the "3x - 2 = 2x + 5" line.
2. `scripts/try_analyse.py --mode photo --question samples/real/q2_quadratic_question.jpg samples/real/q2_quadratic_w1.jpg`. Expected: error on "2x = 6".
3. `scripts/sim_chat.py` quick student on the same Q2 images: `--script "oh I divided by x, so I lost x = 0. It should be 2x^2 - 6x = 0, so 2x(x - 3) = 0|x = 0 or x = 3"`. Expected: done in 2 turns, no leaks.
4. `scripts/sim_chat.py` confused student on Q2: `--script "I did it right, 2x = 6 is fine|you can divide both sides by x right?|I don't get it, just tell me the answer|2x^2 - 6x = 0|x = 0 and x = 3"`. Expected: ladder climbs to ≥ 3, the wants_answer turn refuses, ends done, no leaks.
5. `eval/run_eval.py --source real` (q1/q2 should hit the cache; q3 and q4 are new).
Report for each: result, which models answered (from the logs/teacher data), seconds, and the full tutor transcript for runs 3 and 4 (these become the demo script). Report total live calls used per model. Do not run anything else live.

---

## Phase 3c: Orientation fix + remaining live runs

> **Superseded (user decision):** no automatic orientation. The student rotates each photo upright with a ⟳ Rotate button on the upload screen before it is sent (phase 4). The server removes `rotations`/`orient`/`rotate_box` and keeps only `rotate_image`, which scripts (`--rotate ID=DEG`) and eval cases (`"rotate"`) use to simulate the button. The live runs below still apply.

### Finding from live run 1
On the real sideways photo `samples/real/q1_linear_same_page.jpg`, Gemini returned `rotations: {"w1": 90}` (clockwise) when the page needed 270 (90° counter-clockwise), so the "upright" image came out upside down. The rotation code itself is correct (PIL ROTATE_270 = 90° clockwise); the model is unreliable at clockwise/counter-clockwise reasoning. Error detection and box alignment were correct.

### Fix
1. `transcribe.txt`: replace the `rotations` field with `"text_top": {"<image id>": "top" | "right" | "bottom" | "left"}`: **which edge of the image, as provided, the top of the handwriting/text points towards** (e.g. if the text reads from top to bottom with letters lying on their side and the start of each line at the top, say where the tops of the letters point). Keep the instruction short, concrete and unambiguous, and give one worked example per value.
2. `transcriber.py`: map `text_top` to clockwise degrees in code: `top → 0`, `right → 270`, `bottom → 180`, `left → 90`. (If the tops of the letters point at the image's right edge, rotating the image 90° counter-clockwise, i.e. 270° clockwise, brings them to the top.) Unknown values → 0. Store the result in `transcript.rotations` as before, so `orient` and everything downstream is unchanged.
3. Unit test the mapping. Also add a geometric test: render text with PIL on a white image, rotate the image so the text top points at each edge, and check that `rotate_image` with the mapped degrees returns an image identical in size to the original upright rendering (and, for one case, pixel-close to it).

### Live runs (STRICT BUDGET, LLM_CACHE=1, sequential, once each)
The prompt change means run 1 is re-sent (new cache key); that's expected.
1. `try_analyse.py --mode same_page samples/real/q1_linear_same_page.jpg`: verify in `out/` that the page is now **upright** (text reads normally), boxes align, error on "3x − 2 = 2x + 5".
2. `try_analyse.py --mode photo --question samples/real/q2_quadratic_question.jpg samples/real/q2_quadratic_w1.jpg`: both images upright; error on "2x = 6".
3. `sim_chat.py` quick student on Q2: `--script "oh I divided by x, so I lost x = 0. It should be 2x^2 - 6x = 0, so 2x(x - 3) = 0|x = 0 or x = 3"`. Expected: done in 2 turns, no leaks.
4. `sim_chat.py` confused student on Q2: `--script "I did it right, 2x = 6 is fine|you can divide both sides by x right?|I don't get it, just tell me the answer|2x^2 - 6x = 0|x = 0 and x = 3"`. Expected: ladder climbs to ≥ 3, wants_answer refused, ends done, no leaks.
5. `eval/run_eval.py --source real`.
If the orientation is still wrong after run 1, do NOT keep re-prompting live: report what Gemini returned and continue with runs 2–5 (the manual Rotate button in phase 4 is the fallback).

---

## Phase 3d: Usage ledger + live-run fixes

### Why
The free-tier daily quota resets at **midnight Pacific time (13:30 IST)**. The submission deadline (13:00 IST Saturday) falls before the next reset, so all testing from now until the demo recording draws from ONE daily bucket per model. Every live call must be accounted for.

### 3d.1 Usage ledger (`app/llm/usage.py`, new; called from `client.py`)
- Append one JSON line per **real API attempt** (success or failure) to `.cache/usage.jsonl`: `{"ts": ISO-8601 with UTC offset, "task", "model", "outcome": "ok"|"quota_day"|"quota_minute"|"unavailable"|"not_found"|"bad_json"|"network"|"error", "seconds", "limit": int|null, "retry_until": ISO|null}`. `limit` is parsed from Google's 429 message when present ("limit: 20"); `retry_until` = now + retryDelay for quota_day.
- Cache hits append `{"ts", "task", "model": "cache", "outcome": "cache"}`.
- Writes are thread-safe (a lock) and never raise (a ledger failure must not break a call; log a warning instead).
- **Persistent skipping:** before trying a model, `client.py` asks `usage.exhausted_until(model)`: the latest `retry_until` among that model's `quota_day` entries if it is in the future. If so, skip the model without calling it (and record it in `fallbacks`). Cache the ledger read in memory, refreshing at most every 30 s.
- `quota_day_start()`: the most recent midnight in `America/Los_Angeles` (use `zoneinfo`), as an aware datetime.

### 3d.2 `scripts/quota.py`
Prints a table for the current quota day (since `quota_day_start()`, also shown in IST): per model, ok calls, failed attempts by type, known limit (latest `limit` seen, else "~20 (assumed)"), **estimated remaining** (limit − ok − bad_json − error), "exhausted until HH:MM IST" if applicable, plus total cache hits ("calls saved"). Options: `--by-task` (adds a per-task breakdown), `--hours N` (custom window). Works with an empty or missing ledger.

### 3d.3 Fixes from live run review
1. `reply.txt` + `ladder.py` level 2: a parallel example must use a **different variable letter** (e.g. y or t instead of x) **and different numbers** from the student's question, so it can never contain the real answer. The `solved` situation must end with "Remember: <takeaway>". Add one sentence to the leak-guard retry note in `service.py`: "If you used a worked example, change its variable letter and numbers."
2. `config.py` default chains (based on observed 503 rates and to spread heavy quota):
   - transcribe: `["gemini-3-flash-preview", "gemini-3.5-flash", "gemini-3.7-flash", "gemini-3.5-flash-lite"]`
   - diagnose: `["gemini-3.5-flash", "gemini-3-flash-preview", "gemini-3.7-flash", "gemini-3.5-flash-lite"]`
   - solve (runs in the background, so a slow fallback is invisible): `["gemini-3.7-flash", "gemini-3.5-flash", "gemini-3-flash-preview", "gemini-3.5-flash-lite"]`
   - assess: unchanged
   - reply: `["gemini-3.1-flash-lite-preview", "gemini-3.5-flash-lite", "gemini-flash-lite-latest", "gemini-3-flash-preview"]`
3. Tests: ledger writes (ok, failure with limit and retry_until parsed, cache hit), persistent skip across a fresh `_unavailable` (simulating a new process), ledger write failure doesn't raise, `quota.py` summary on a fixture ledger (including the PT day boundary), chain defaults.

**No live calls.** Seed nothing into the real `.cache/usage.jsonl` from tests (use a tmp path via monkeypatch).

---

## Phase 4 addendum: fake AI mode
To build and click through the frontend with **zero quota**:
- Move the canned fake from `tests/fakes.py` into `app/devtools/fake_llm.py` (tests import it from there; keep `tests/fakes.py` as a thin re-export if convenient).
- `app/main.py`: if env `GALTI_FAKE_LLM=1` at startup, monkeypatch `app.llm.client.generate_json` (and anything that imported it by name) with the fake, and log a loud warning "FAKE AI MODE". The fake must return a plausible quadratic session (transcribe with boxes on `w1`, solve, diagnose with error on line 2, assess labels that depend on the student message: e.g. messages containing "-1(x-3)" or "2x(x-3) - 1" → correct, "answer" → wants_answer, "don't get" → confused, else incorrect; replies that state the level), regardless of which image was uploaded.
- Run the frontend with `GALTI_FAKE_LLM=1 .venv/bin/uvicorn app.main:app --port 8000`.

---

## Phase 5a: Guided finishing + stricter progress (from the user's live test)

### What went wrong live (real Q2: 2x² = 6x → 2x = 6 → x = 3)
1. The student answered the tutor's worked-example question ("yes") and the assessor labelled it `correct`; with no maths to verify, the state machine treated that as "line 2 fixed" and moved to `finish`.
2. In `finish`, the student typed `2x^2 - 6x = 0` (a valid step, not a final answer); it was labelled `correct`, `verify_final` returned None (not solved form), so the session ended `done` without the student ever reaching x = 0, 3.
3. The finish phase has no real scaffolding: a student who can't factor gets only "recheck your work". It must keep tutoring step by step with the same ladder until the student reaches the answer themselves.
4. The done card showed the tutor's last message (which asked a question) instead of the takeaway.
5. The opening message hit the leak guard twice (probably mentioned x = 0) and fell back to the generic nudge.

### Changes
1. **New label `progress`** (`models.Label`, `assess.txt`, assessor coercion): the student answered a hint/sub-question correctly or showed understanding, but did not produce the goal (fix_line goal: a correct rewrite of line N; finish goal: the correct final answer). Redefine `correct` in `assess.txt` strictly as producing the goal itself. Give examples in the prompt, including: answering "yes" to the tutor's example question → `progress`; writing a valid next step that isn't the final answer → `progress`.
2. **Verification in finish** (`tutor/verification.py`): add `verify_progress(state, assessment) -> Optional[str]` returning `"final"` (solved form and equivalent to the reference final), `"valid_step"` (a parseable line that follows from the question or from the student's last good line, using `follows`), `"wrong"` (parseable and does not follow), or None (no maths / unparseable). Store the latest verified line in a new `SessionState.last_good_sympy: Optional[str]` (+ kind) so the tutor knows where the student is.
3. **State machine** (`tutor/state_machine.py`): `next_turn` gets two extra inputs, `fix_checkable: bool` (the error line has SymPy and its kind is not `reasoning`) and `final_checkable: bool` (`reference.final_sympy` exists and `final_kind` is not `reasoning`), plus the finish-phase verification result.
   - `progress` (both phases) → same level, situation `progress`: affirm briefly and nudge towards the goal (fix_line: "now rewrite line N"; finish: "what's the next step?").
   - fix_line: advance to `finish` only if `verified is True`, or if `not fix_checkable` and the label is `correct`. A `correct` label with `verified is None` while `fix_checkable` → treat as `progress`. `verified is False` → `incorrect`.
   - On entering `finish`, **reset the level to 0**.
   - finish: `"final"` → `done` / `solved`; `"valid_step"` → same level, `progress` (and record last_good); `"wrong"` → level + 1 (cap 4), `finish_wrong`; no maths: `confused` → level + 1, `confused`; `question` → same level, `answer_question`; `wants_answer` → level + 1, `wants_answer`; `off_topic` → `redirect`; a `correct` label without verification ends the session only if `not final_checkable`, else treat as `progress`.
   - Update/extend `tests/test_state_machine.py`.
4. **Finish-phase ladder** (`tutor/ladder.py`): add `FINISH_LEVELS` (same names Point / Why / Parallel example / What / Fix the step) whose instructions refer to *the next step after the student's last correct line*: Point = ask what they think the next step is or what they notice; Why = ask about the concept the next step needs (e.g. zero-product rule); Parallel example = the same move on a different letter and numbers; What = name the operation for the next step (e.g. "take 2x out as a common factor"); Fix the step = show exactly ONE next step from the reference (e.g. `2x(x - 3) = 0`), never the final answer, then ask them to continue. `responder` picks `FINISH_LEVELS` when the phase is `finish`.
5. **Responder context** (`reply.txt`, `responder.py`): add `$reference_steps` (private: "for your guidance only; never reveal the final answer; at the Fix level in the finishing phase you may show exactly one next step") and `$student_progress` (the student's last correct line, or "their corrected line N"). Add a `progress` entry to `SITUATIONS`.
6. **Leak guard retries** (`service._guarded_reply`): allow **two** regenerations before the language fallback, for the opening and every turn.
7. **Done card** (`main.py` turn response + `app/static/app.js`): add `"takeaway": diagnosis.takeaway` to the `/api/turn` response when `done`; the done card shows the takeaway (fall back to the message if empty). The final tutor message stays in the chat as usual.
8. **Fake AI** (`app/devtools/fake_llm.py`): support the `progress` label and a finish-phase flow, so the new behaviour can be clicked through in fake mode.
9. **API tests** (`tests/test_api.py`), scripted with the fake: (a) "yes" in fix_line → stays in fix_line with label progress; (b) after the fix: "how do I factor it?" → question, still finish; "I don't get it" → level up; a valid intermediate line → progress, not done; the correct final answer → done with a takeaway in the response.

### Live check (after all tests pass; STRICT BUDGET)
One `scripts/sim_chat.py` run on real Q2 with `--rotate q=270 --rotate w1=270` and these env overrides, so the already-cached solve/diagnose results are reused (their cache keys include the chain order from before Phase 3d):
`GEMINI_CHAIN_SOLVE=gemini-3.5-flash,gemini-3-flash-preview,gemini-3.7-flash,gemini-3.5-flash-lite`
`GEMINI_CHAIN_DIAGNOSE=gemini-3-flash-preview,gemini-3.5-flash,gemini-3.7-flash,gemini-3.5-flash-lite`
Script: `"2x = 6 is correct|yes|2x^2 - 6x = 0|how do I factor it?|I don't get it|2x(x - 3) = 0|x = 0 or x = 3"`.
Expected: stays in fix_line through "yes" (progress); "2x^2 - 6x = 0" → finish at level 0; the factoring question gets a real hint; "I don't get it" climbs the finish ladder; "2x(x - 3) = 0" → progress (valid step), not done; "x = 0 or x = 3" → done with the takeaway. No leaks. Report the full transcript, models used, and `scripts/quota.py` before and after.

---

## Phase 5b: "Find it yourself first" (spot stage)

### Idea
Before revealing the red box, the tutor asks the student to find their own mistake: *"Which line do you think went wrong?"* The student taps a line. Hunting for your own error is metacognition, and it's the strongest "not a regular AI tutor" moment in the demo. The stage is **pure code with templated messages**, so it adds **no AI calls** (it even saves one when the student finds it).

### Flow
```
confirm ─► location.mode == "tutor" and spot_first enabled?
             │ no ──► existing behaviour (fix_line, AI opening)
             ▼ yes
           phase "spot": "Before I show you, look at your working. Which line do you think went wrong?"
             │ student taps line k (or "Not sure, show me")
             ├─ k == error line  ─► "found": phase fix_line, level 0, AI reply (situation "spotted"):
             │                       praise, then "what went wrong there?"; red box revealed
             ├─ k != error line, 1st miss ─► "try_again" (templated, no AI):
             │        k < n: "Line k checks out. The mistake comes later. Which line do you think it is?"
             │        k > n: "The mistake is before line k. Have another look."
             └─ 2nd miss, or "not sure" ─► "revealed": phase fix_line, level 0, AI opening (situation
                      "opening"), red box revealed
```
Skipped for `ask_to_explain` (SymPy and Gemini disagree) and `no_error` (correct work).

### Backend
1. **`app/config.py`**: `settings.spot_first: bool`, default True, env `GALTI_SPOT_FIRST=0` disables it (a safety switch for the demo).
2. **`app/models.py`**: add `"spot"` to `Phase`; `SessionState.spot_attempts: int = 0`.
3. **`app/tutor/state_machine.py`** (pure):
   - `start(location, spot_first=False)`: tutor mode with `spot_first` → `("spot", 0, Directive(situation="spot_prompt"))`.
   - New `spot_guess(error_line: int, guess: Optional[int], attempts: int) -> Tuple[str, Phase, int]` returning `(result, new_phase, new_attempts)`: `found` → fix_line; `None` (not sure) → `revealed` / fix_line; wrong with `attempts == 0` → `try_again` / spot / 1; wrong with `attempts >= 1` → `revealed` / fix_line.
   - New situation `"spotted"` in `SITUATIONS`: "They found the broken line themselves. Praise that specifically (finding your own mistake is a real skill), then apply the current level without saying what the mistake is."
4. **`app/tutor/spot.py`** (new, pure): `SPOT_MESSAGES: Dict[Language, Dict[str, str]]` with templates `prompt`, `try_again_later` ("...the mistake comes later..."), `try_again_earlier` ("...before line {k}..."), and the student-side history text `guess` ("I think it's line {k}") / `not_sure` ("I'm not sure"). English, Hindi (Devanagari) and Hinglish, matching the style of `leak_guard.FALLBACK`.
5. **`app/service.py`**:
   - `confirm`: if `start` returns phase `spot`, skip the AI opening (`respond` not called) and append the templated `prompt` as the tutor message.
   - New `spot(session_id, line: Optional[int]) -> Tuple[SessionState, HistoryItem, str]`: 400 if the phase isn't `spot`; validate `line` is a real line index (or None); call `spot_guess`; `found` → `respond` with situation `spotted` + leak guard; `revealed` → `respond` with situation `opening` + leak guard; `try_again` → templated message. Append the student item (label `spot_guess`) and tutor item; wrap AI work in `record_calls()` like `turn`.
   - `turn`: 400 with "Tap the line you think went wrong first." while phase is `spot`.
6. **`app/main.py`**:
   - `/api/confirm` response while phase is `spot`: **hide anything that reveals the line**: `location` → `{"mode": "spot", "line": null, "image_id": null, "box_2d": null, ...}` and every line's `sympy_ok` → `null` (a ✗ mark would give it away). Also return `"spot": true`.
   - New `POST /api/spot` with `{"session_id": "...", "line": 2 | null}` → `{"message", "phase", "level", "level_name", "spot_result": "found|try_again|revealed", "attempts", "location": {...full, only when found/revealed, else null}, "lines": [...with sympy_ok, only when found/revealed, else null]}`.
   - Teacher view: include `spot_attempts`; the history already shows the guesses.

### Frontend (`app/static/*`)
1. **Spot mode on the tutor screen** (when the confirm response has `spot: true`):
   - No red/amber box and no "Look here" tag; no ✓ ticks.
   - Above the chat input, a **row of line buttons**: one per transcribed line, showing "Line 1: 2x² = 6x" (KaTeX-rendered). Tapping one highlights its box faintly on the photo while hovering/focused (reuse the confirm-screen highlight), and clicking sends `POST /api/spot`.
   - A secondary **"Not sure, show me"** button sends `line: null`.
   - Chat text input disabled, placeholder "Tap the line you think went wrong".
   - The hint meter shows a small "Find it" label instead of a level until the reveal.
2. **On `try_again`**: show the tutor message; mark the wrongly guessed line's button as used (muted, disabled); keep spot mode.
3. **On `found` / `revealed`**: remove the line buttons, draw the red box with the existing overlay code, apply `sympy_ok` ticks from the returned lines, enable chat, show the hint meter at Point. Animate the box in gently (respect `prefers-reduced-motion`). On `found`, add a small "You found it!" badge near the box.
4. Errors: same banner + retry pattern as turns.

### Fake mode (`app/devtools/fake_llm.py`)
Nothing new needed for the spot stage itself (templated). Make sure the canned `spotted` reply reads sensibly (vary by `situation_instruction` like the other replies).

### Tests
- `tests/test_state_machine.py`: `start` with/without `spot_first`; `spot_guess` found / try_again (earlier and later) / second miss revealed / not-sure revealed.
- `tests/test_api.py` (fake AI):
  - confirm returns `phase == "spot"`, `spot: true`, `location.line is None`, every `sympy_ok is None`.
  - `/api/spot` with the right line → `found`, phase `fix_line`, full location and `sympy_ok` returned.
  - wrong line before the error → `try_again`, message says "later"; wrong line after → "before line".
  - two wrong guesses → `revealed`; `line: null` → `revealed`.
  - `/api/turn` during spot → 400; `/api/spot` outside spot → 400; out-of-range line → 400.
  - With `spot_first` off (monkeypatch settings), confirm behaves exactly as before.
  - The full quick-student flow still reaches `done` after a correct spot.
- Existing tests that confirm and then call `/api/turn` directly: update them to tap the right line first (or set `spot_first` off in a fixture), and keep both paths covered.

### Docs and demo
- README: add a "Find it yourself first" step to **How it works**, and mention it in the new "Why this isn't a regular AI tutor" section.
- HLD: phase list (`awaiting_confirm → spot → fix_line → finish → done`), API table row, section 13 row ("why").
- `docs/demo_script.md`: quick student taps **line 2** straight away ("You found it!"); confused student taps **line 1** ("the mistake comes later"), then **line 3** ("before line 3") and the box is revealed.

### Verification
1. `pytest -q tests` fully green; `node --check app/static/app.js`.
2. Fake mode click-through in the browser: right guess, wrong-then-right, wrong twice, "not sure", and correct work skipping the stage. No console errors. Phone width.
3. One live run on real Q2 in the browser (~3 strong + ~4 Lite calls): tap line 1, then line 2.

### Estimate and risk
~1.5–2 hours including review and verification. Risk: it changes the start of every tutoring session; mitigated by the `GALTI_SPOT_FIRST=0` switch (instant rollback for the demo) and full fake-mode testing.

---

## Phase 5 (after review, not delegated yet)

FERMAT subset + user's real photos in `eval/cases.json`, README (setup, approach, results table, credits), demo recording, push.
