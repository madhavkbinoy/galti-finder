# Galti Finder: High-Level Design

> **Status: as built** (updated after implementation). Section 13 lists what changed from the original plan and why.

## 0. Summary

A Class 10 student uploads the **question** (photo, same page, or typed) and **1–3 photos of their working**. The system reads the working exactly as written, finds the earliest line where the reasoning broke, draws a box around that line on the photo, and coaches the student to fix it themselves. Hints get stronger only as much as the student needs, and the final answer is never revealed.

**Guiding principle:** Gemini reads and talks; code checks the maths and controls the teaching.

**Constraints:**
- Python
- Gemini free tier, so about 3 calls per attempt and 2 per turn
- Built in one day
- Every part must be explainable at Stage 2

## 1. Tech stack

| Layer | Tool | Why |
|---|---|---|
| Language | Python 3.9+ | Available locally; all dependencies support it |
| Web server | FastAPI + Uvicorn | Minimal code, built-in validation, auto docs at `/docs` |
| Data shapes | Pydantic | Fixed shapes between modules; bad AI output is caught early |
| Uploads | python-multipart | Required by FastAPI for file uploads |
| AI model | `gemini-3.5-flash` (main) and `gemini-3.5-flash-lite` (light: assessor) via `google-genai`, key from Google AI Studio | Free tier, strong handwriting reading, multi-image input, bounding boxes, JSON output. Chosen by testing: newer Flash models took 100+ s per call on the free tier. Both names set in `.env`. |
| Images | Pillow + pillow-heif | EXIF rotation fix, resize, iPhone HEIC support |
| Maths checking | SymPy | Deterministic step-equivalence checks |
| Secrets | python-dotenv, `.env` (git-ignored), `.env.example` | No keys committed |
| Frontend | Plain HTML/CSS/JS served by FastAPI, `<canvas>` overlay | No build step |
| Maths display | KaTeX (CDN) | Renders fractions and powers in chat |
| Tests | pytest | Unit tests for the no-AI modules |
| Demo | QuickTime screen recording, linked in the README | Required deliverable |

## 2. Package layout

```
galti-finder/
├── app/
│   ├── main.py              # API layer (FastAPI routes); GALTI_FAKE_LLM=1 switches on fake AI
│   ├── service.py           # orchestration: upload → confirm → turn → teacher view
│   ├── config.py            # settings + per-task model fallback chains
│   ├── models.py            # shared data shapes (Pydantic)
│   ├── image_prep.py        # normalise, tag and rotate images
│   ├── llm/
│   │   ├── client.py        # the ONLY module that talks to Gemini (fallback, cache, call log)
│   │   ├── usage.py         # usage ledger: every real call, quota-day accounting
│   │   └── prompts/         # transcribe / solve / diagnose / assess / reply .txt
│   ├── pipeline/            # runs once per attempt
│   │   ├── transcriber.py
│   │   ├── solver.py
│   │   ├── diagnoser.py
│   │   ├── locator.py
│   │   └── analyse.py       # solve → diagnose → SymPy → locate
│   ├── verify/
│   │   └── sympy_checker.py # deterministic maths checks
│   ├── tutor/               # runs once per student message
│   │   ├── ladder.py
│   │   ├── state_machine.py
│   │   ├── spot.py          # templated "find it yourself first" messages, no AI
│   │   ├── assessor.py
│   │   ├── verification.py  # SymPy check of the student's fix / final answer
│   │   ├── responder.py
│   │   └── leak_guard.py
│   ├── session/
│   │   └── store.py         # in-memory sessions + background solve futures
│   ├── devtools/
│   │   └── fake_llm.py      # canned AI responses for zero-quota UI work and tests
│   └── static/              # index.html, app.js, styles.css
├── eval/                    # cases.json (synthetic + real), run_eval.py, results.md
├── scripts/                 # try_transcribe, try_analyse, sim_chat, quota, sample generators
├── samples/synthetic/       # handwriting-style test pages (real photos stay local, git-ignored)
├── tests/                   # offline pytest suite
├── docs/HLD.md, docs/BUILD_PLAN.md
├── .env.example
└── README.md
```

**Layering rules:**
1. Only `llm/client.py` imports the Gemini SDK.
2. `verify/`, `locator`, `state_machine`, `ladder`, `verification` and `leak_guard` contain no AI: pure, unit-testable code.
3. `main.py` only routes requests. All logic lives in `pipeline/` and `tutor/`.

## 3. Dependency diagram

```
                           main.py (API)
             ┌───────────────┼───────────────────┐
             ▼               ▼                   ▼
       image_prep       pipeline/*            tutor/*
                    ┌────────┴───────┐    ┌──────┴───────┐
              transcriber   solver   assessor      responder
              diagnoser     locator     │              │
                  │            │        ▼              ▼
                  │            │   state_machine   leak_guard
                  │            │      ladder
                  ▼            ▼        │
              llm/client   verify/sympy_checker ◄──┘ (checks fixes & final answers)
                  │
              Gemini API
                         session/store ◄── main.py
                         models.py     ◄── everyone
```

## 4. Input modes

| Mode | Question | Working | Typical case |
|---|---|---|---|
| A. Separate photo | 1 photo | 1–3 photos | Textbook question + notebook working (most common) |
| B. Same page | in working page 1 | 1–3 photos | Student copied the question at the top |
| C. Typed | text box | 1–3 photos | Short question, or unclear question photo |

Rules:
- Line numbers continue across working pages.
- In mode B, lines that just restate the question are not counted as steps.
- An optional "What's confusing you?" text box is available in every mode.

## 5. Modules

### 5.1 Infrastructure

| Module | Responsibility | Interface | AI? |
|---|---|---|---|
| `config.py` | Reads the API key, model name, default language, max working pages (3) and retry limits from `.env`. Fails with a clear message if the key is missing. | `settings.*` | No |
| `models.py` | Single source of truth for data shapes (section 6) | — | No |
| `image_prep.py` | For each image: fix EXIF rotation, convert to RGB (HEIC supported), resize to about 1600px, and tag with an ID and role (`question` / `working`) and page number. The same normalised images go to Gemini and the browser, so the boxes line up. `rotate_image` is used by scripts/eval to simulate the student's rotate buttons. | `prepare_images(question, working) → [TaggedImage]`, `rotate_image(img, deg)` | No |
| `llm/client.py` | Sends a prompt with zero or more labelled images and returns JSON. Retries with backoff on 429, counts calls per session, raises a clean error on malformed JSON. | `generate_json(task, variables, images=[]) → dict` | Wrapper |
| `llm/prompts/` | One template per AI task, kept out of code | — | — |
| `session/store.py` | In-memory sessions keyed by ID (swappable for Redis) | `create / get / save` | No |

### 5.2 Pipeline (once per attempt)

| Module | Responsibility | In → Out | AI? |
|---|---|---|---|
| `transcriber.py` | **Call 1.** All images go in one call, each labelled (`Image q: QUESTION`, `Image w1: WORKING page 1`, …), with different instructions per role.<br>**Question image:** read accurately; set `has_diagram`; write a `diagram_description`.<br>**Working images:** copy every line exactly as written, mistakes included, fixing nothing. For each line return the text, SymPy form, line kind, `image_id` and bounding box.<br>**Mode B:** split the question from the working; lines that only restate the question are dropped from the steps.<br>**Mode C:** read only the working. | images (+ typed question) → `Transcript` | Gemini vision |
| `solver.py` | **Call 2.** Solves the question without seeing the student's work. Gets the question text, plus the question image when `has_diagram`. Returns numbered reference steps, the final answer, the final answer in SymPy form, and answer forms for the leak guard. | question (+ image) → `Reference` | Gemini (thinking) |
| `verify/sympy_checker.py` | Checks each line against the previous checkable line, by line kind:<br>• `equation` → same real solution set<br>• `system` → same joint solution<br>• `expression` → simplifies to equal, plus a numeric spot check<br>• `arithmetic` → checked on its own: are the claimed-equal numbers equal? (small tolerance when decimals are used)<br>• `reasoning` → no check (None)<br>After a system, single equations are checked as *implied by* the system (elimination produces weaker equations).<br>Also verifies student fixes (any equivalent form) and final answers (must be in solved form). | lines → `[True/False/None]` | No |
| `diagnoser.py` | **Call 3.** Inputs: confirmed question, confirmed indexed lines, reference solution. Returns the earliest wrong line or −1, a one-line error description, what was correct before it, an understanding type (careless / misinterpret / right-idea / imprecise / guess) and a confidence. Also re-converts edited lines and an edited question into SymPy form. | `Transcript` + `Reference` → `Diagnosis` | Gemini (thinking) |
| `locator.py` | Combines the verdicts:<br>• Gemini and SymPy agree → confident<br>• SymPy False on a line it can check → SymPy wins<br>• Gemini flags a line SymPy can't check → Gemini's answer, lower confidence<br>• Conflict or low confidence → `mode = ask_to_explain` | `Diagnosis` + SymPy results → `ErrorLocation` | No |

### 5.3 Tutor (once per student message)

| Module | Responsibility | In → Out | AI? |
|---|---|---|---|
| `ladder.py` | Five levels: **0 Point → 1 Why → 2 Parallel example → 3 What → 4 Fix the step**, each with a move type (Probing / Focus / Telling). Two sets of instructions: `LEVELS` for fixing the broken line, `FINISH_LEVELS` for each next step afterwards. Parallel examples use a different letter and numbers. Level 4 shows only the corrected line (or one next step). No level reveals the final answer. | constants | No |
| `assessor.py` | **Call A.** Labels the student's message: `correct` (produced the goal itself) / `progress` (answered a hint question or wrote a valid step, but not the goal) / `incorrect` / `confused` / `question` / `off_topic` / `wants_answer`. Extracts any maths as SymPy. | message + summary → `Assessment` | Gemini (small) |
| `state_machine.py` | 1. A SymPy verdict on the student's maths overrides the AI label.<br>2. **Stage changes need SymPy when the maths is checkable:** `fix_line → finish` only when SymPy confirms the rewritten line; `finish → done` only when SymPy confirms the final answer. An unverified "correct" counts as `progress`.<br>3. Transitions in both stages:<br>• progress → same level, nudge towards the goal<br>• incorrect or confused → level +1 (simpler language when confused)<br>• question → answer it, same level<br>• off-topic → redirect<br>• wants answer → kind refusal, level +1<br>4. Entering `finish` resets the level to 0. Phases: `awaiting_confirm → spot → fix_line → finish → done` (or `explain → done` for correct work). The `spot` stage ("find it yourself first") is skipped for `ask_to_explain`/`no_error` and can be switched off with `GALTI_SPOT_FIRST=0`. | `Assessment` + state → new state + `Directive` | No |
| `responder.py` | **Call B.** One JSON response with a hidden plan (error type → strategy → intention) and the reply. Context: compact state summary, the private reference solution, the student's last verified line, working image(s), plus the question image if it has a diagram. Reply rules: at most 3 sentences, one question, quote the student's own line, values in words ("when x is zero") rather than `x = 0`, in the session language (English in the UI). The takeaway rule is only passed in once the problem is solved; for correct work the tutor is told there is no mistake. | `Directive` + summary + images → `TutorReply` | Gemini |
| `leak_guard.py` | Checks the reply for any form of the final answer, and for the corrected step at levels below 4, ignoring anything the student already wrote themselves. On a hit, regenerates up to twice, then falls back to a safe nudge matched to the hint level. | reply + state → pass/fail | No |

## 6. Data shapes (`models.py`)

```
TaggedImage   { id ("q", "w1", "w2"...), role: question|working, page?, jpeg }

Line          { index, written, sympy?, kind: equation|system|expression|arithmetic|reasoning,
                image_id, box_2d?, sympy_ok? }

Transcript    { question_text, question_sympy?, question_kind,
                question_source: photo|same_page|typed,
                has_diagram, diagram_description?,
                lines[Line] }

Reference     { steps[], final_answer, final_sympy?, answer_forms[] }

Diagnosis     { first_error_line (-1 = none), error_description,
                correct_so_far, understanding_type, confidence }

ErrorLocation { line, image_id, box_2d?, source: agree|sympy|ai,
                confident, mode: tutor|ask_to_explain|no_error }

Assessment    { label: correct|progress|incorrect|confused|question|off_topic|wants_answer,
                student_math_sympy?, student_math_kind, note }
Directive     { level, phase, situation, allow_corrected_step }
TutorReply    { plan{error_type, strategy, intention}, message }

SessionState  {
  id, language, images[TaggedImage], student_question?,
  transcript, reference, diagnosis, location,
  phase, ladder_level (0..4), stuck_count,
  last_good_sympy?, last_good_kind, last_good_text?   # the student's latest verified line
  history[{role, text, label?, level?}],
  llm_calls, calls[{stage, task, model, seconds, cached, fallbacks}]
}
```

`box_2d` follows Gemini's convention: `[ymin, xmin, ymax, xmax]` normalised to 0–1000.

## 7. API (`main.py`)

| Endpoint | Input | Does | Gemini calls |
|---|---|---|---|
| `POST /api/upload` | `question_mode` (photo / same_page / typed), `question_photo?`, `question_text?`, `working_photos[1..3]`, `language`, `student_question?` | Validates the question is present; prepares images; transcribes; creates the session. Returns images, question text and lines with boxes for the confirm screen. | 1 |
| `POST /api/confirm` | `session_id`, edited question text, edited lines | Solve → diagnose + SymPy → locate. With `spot_first` on (default), the location and every `sympy_ok` are hidden and phase is `spot`, templated prompt only, no opening AI call; otherwise an AI opening message as before. | 2 (spot) or 3 |
| `POST /api/spot` | `session_id`, `line` (or `null` for "not sure") | Pure-code `spot_guess`: right line or "not sure" → reveal (AI opening-style reply, phase `fix_line`); first wrong guess → templated "try again" nudge, stays `spot`; second wrong guess → reveal. | 0 (try again) or 1 (reveal) |
| `POST /api/turn` | `session_id`, `message` | Assess → state machine → reply → leak guard. 400 while phase is `spot`. | 2 (+1 if regenerated) |
| `GET /api/session/{id}/teacher` | — | Teacher view data (incl. `spot_attempts`) | 0 |

## 8. Flows

**Upload → confirm → first hint**
```
question (photo | same page | typed) + working photos
  → image_prep (tag q / w1..w3)
  → transcriber ──► CONFIRM SCREEN: student edits question + lines
  → solver (question + diagram image if any)
  → diagnoser ─┐
  sympy_checker┴─► locator ─► state_machine(start)
  → responder → leak_guard
  → TUTOR SCREEN: red box on the right page + opening message
```

**Each turn**
```
message → assessor → sympy_checker (if maths) → state_machine
        → responder → leak_guard ─(fail)→ responder (once) → UI
```

**Special paths**

| Situation | Behaviour |
|---|---|
| No error (−1, SymPy agrees) | Praise, ask the student to explain one key step, then done. Tests for false alarms. |
| Uncertain location | "Can you walk me through how you got from line 2 to line 3?" |
| Mode B, question lines miscopied | Not counted as a student step; student fixes it on the confirm screen |
| Unreadable photo / no lines found | Ask for a clearer photo of that page |
| Question missing or unreadable | Confirm screen asks the student to type it |
| Rate limited | Client backs off, then "busy, try again in a moment" |

## 8b. Latency

An image call on the free tier takes about 15–20 s. Two measures keep the wait acceptable:
1. **Background solve:** `solver` starts as soon as transcription finishes, while the student is still checking lines on the confirm screen. On confirm, only the diagnosis remains (re-solved only if the student edited the question).
2. **Progress messages:** "Reading your work…", "Checking each step…", "Finding where it went wrong…".

## 9. Frontend (`static/`)

1. **Upload:**
   - question mode tabs: Photo / Same page / Type it
   - working photo slots (1–3)
   - **rotate left / right buttons on every photo**: the browser redraws the photo through a canvas and uploads it upright, so the server never has to guess orientation
   - (no language selector: English only in the UI; the API still accepts `language` for future Hindi/Hinglish)
   - optional "What's confusing you?" box
2. **Confirm:**
   - question thumbnail and editable question text
   - working photo(s) with editable transcribed lines
   - "Looks right" button
3. **Tutor:**
   - **"Find it yourself first":** line buttons instead of chat, no red box, until the student guesses right, says "not sure", or misses twice; then the reveal animates in (a "You found it!" badge on a first-try correct guess)
   - question thumbnail (tap to expand a diagram)
   - working page(s) with a red box on the error line, drawn on the correct page (fallback: highlight the line in the list)
   - chat panel
   - (no hint-level meter on the student screen: the level is shown in the teacher view)
   - teacher-view toggle:
     - SymPy ✓/✗ per line
     - diagnosis
     - verdict source
     - hidden plan
     - ladder history
     - call log: stage, task, **which model answered**, seconds, cache hit, fallbacks

## 10. Gemini call budget

| Stage | Calls |
|---|---|
| Upload (all images in one call) | 1 |
| Confirm (solve + diagnose + opening reply) | 3 |
| Each turn (assess + reply) | 2, plus 1 on a rare leak regenerate |
| Quick student (2 turns) | ≈ 8 (3 heavy + 5 light) |
| Confused student (5 turns) | ≈ 14 (3 heavy + 11 light) |

**Model routing (free tier, ~20 requests/day per model, reset at midnight Pacific = 13:30 IST):**

| Task | Chain (first choice → fallbacks) |
|---|---|
| transcribe | gemini-3-flash-preview → 3.5-flash → 3.7-flash → 3.5-flash-lite |
| solve (background) | gemini-3.7-flash → 3.5-flash → 3-flash-preview → 3.5-flash-lite |
| diagnose | gemini-3.5-flash → 3-flash-preview → 3.7-flash → 3.5-flash-lite |
| assess | gemini-3.1-flash-lite → flash-lite-latest → 3.1-flash-lite-preview → 3.5-flash-lite |
| reply | gemini-3.1-flash-lite-preview → 3.5-flash-lite → flash-lite-latest → 3-flash-preview |

Each task starts on a different model so quotas drain in parallel. Overrides: `GEMINI_CHAIN_<TASK>` in `.env`.

## 11. Evaluation (offline)

| Item | Content |
|---|---|
| `eval/cases.json` | Synthetic handwriting-style pages (quadratic sign slip, identity, simultaneous equations, arithmetic slip, correct AP, inverted trig ratio) and the author's real photos (linear, quadratic lost root, correct AP, trig value). Real cases are scored by whether the flagged line *contains* the wrong part, so line numbering doesn't matter. |
| `run_eval.py` | Runs transcribe → analyse and reports error-line accuracy (incl. −1), false alarms, SymPy–Gemini agreement and timing; quota failures are reported separately from pipeline failures. |
| `scripts/sim_chat.py` | Scripted quick and confused students through the real tutor pipeline; reports levels, labels, SymPy verification and leaks. |
| Planned but not built | A FERMAT subset (quota too small to evaluate at scale) and an MRBench hand-scored rubric. |

## 12. Build order

1. **Reading and checking:** `config`, `models`, `llm/client`, `image_prep` (multi-image), `transcriber`, `sympy_checker`. Test all three input modes on real photos.
2. **Finding the error:** `solver`, `diagnoser`, `locator`, plus `run_eval` on the FERMAT subset.
3. **Tutoring:** `ladder`, `state_machine`, `assessor`, `responder`, `leak_guard`.
4. **Frontend:** upload (3 modes), confirm, tutor, teacher view.
5. **Delivery:** `sim_students`, demo photos, video, README, push.

## 13. Changes from the original plan

| Planned | Built | Why |
|---|---|---|
| A single Gemini model | **Per-task model chains with fallback** + usage ledger + `scripts/quota.py` | Free tier is ~20 requests/day per model; billing was ruled out |
| Rotation handled only via EXIF | **Rotate buttons before upload** | Real photos were sideways with no EXIF hint; asking Gemini for the rotation failed on a real photo (it confused clockwise and counter-clockwise), so a deterministic student action replaced it |
| — | **`arithmetic` line kind** | Calculation slips are a top error type; SymPy can check them on their own |
| — | **Dev response cache** (`LLM_CACHE=1`) and **fake-AI mode** (`GALTI_FAKE_LLM=1`) | Test and build the UI without spending quota |
| Leak guard on answer strings | **Ignores answers the student already wrote** | A partly correct student answer (x = 3 of x = 0, 3) was triggering false leaks |
| Parallel examples | **Must use a different letter and numbers** | Examples reusing x collided with the answer and were blocked |
| FERMAT eval subset | Not done | Quota; evaluated on own photos + synthetic pages instead |
| Session ends when the AI says "correct" | **SymPy must confirm the fix and the final answer**; new `progress` label | Live test: answering "yes" to a hint question skipped the fix, and a valid middle step ended the session early |
| "Finish the problem" was a single nudge | **A full hint ladder for each next step** (`FINISH_LEVELS`) | A student who couldn't factor after fixing the line was left stuck |
| Numeric lines compared as parsed values | **Compared by text and value; bare guesses don't count** | SymPy evaluates numbers while parsing, which hid real fixes, and "is the answer 7/2?" was confirmed as a fix |
| Takeaway available in every reply | **Only passed to the model once solved** | The model stated the rule before the student had finished |
| — | **Values written in words** in hints | "x = 0" is half the answer, so hints mentioning it were blocked |
| — | **Demo-mode banner** (`/api/mode`) | Fake mode looked like the app misreading the photo |
| — | **"Find it yourself first" spot stage** (`tutor/spot.py`, `POST /api/spot`) | Hunting for your own mistake before it's shown is metacognition and the strongest "not a regular AI tutor" moment; pure code, so it costs no quota and can be switched off with `GALTI_SPOT_FIRST=0` |

## Appendix A: Who does what

| Job | Done by | AI or code |
|---|---|---|
| Reading handwriting | Gemini (vision) | AI |
| Catching misreads | Student, on the confirm screen | Human |
| Reference solution | Gemini, solving blind | AI |
| Is line n valid? (algebra/arithmetic) | SymPy | Code |
| Is a word-problem or proof step valid? | Gemini | AI |
| Final call on the broken line | locator rules | Code |
| What kind of reply the student gave | Gemini (assessor) | AI |
| Whether the student's fix is correct | SymPy (overrides AI) | Code |
| How much help to give | state machine + ladder | Code |
| Wording the hint, in the student's language | Gemini (responder) | AI |
| Never revealing the answer | leak guard | Code |

## Appendix B: Worked example

**Question:** Solve by factorisation: 2x² − 7x + 3 = 0 (correct answer x = 1/2, 3)

**Student working:**
```
1.  2x² − 6x − x + 3 = 0
2.  2x(x − 3) + 1(x − 3) = 0        ← should be −1(x − 3)
3.  (2x + 1)(x − 3) = 0
4.  x = −1/2 , x = 3
```

**SymPy check:** question {1/2, 3} → line 1 {1/2, 3} ✅ → line 2 {−1/2, 3} ❌. Gemini also flags line 2, so the location is confident.

**Opening (level 0):** "Nice work splitting −7x into −6x and −x in line 1. I've circled line 2: if you multiply it back out, do you get line 1 again?"

**Quick student:** spots that it should be −1(x − 3). SymPy verifies the fix, the phase moves to finish, the student writes x = 1/2, 3, SymPy verifies the answer, and the session is done. Level 0 throughout.

**Confused student:**
1. "Looks fine" → level 1 (Why)
2. "(x + 3)?" (SymPy ❌) → level 2 (parallel example with −y + 5)
3. "Just tell me the answer" → kind refusal, level 3 (What)
4. Writes the corrected line 2 (SymPy ✅) → finish
5. Writes x = 1/2, 3 → done

**Leak guard:** if a draft reply contains "x=1/2" before the student reaches it, it is rejected and regenerated.
