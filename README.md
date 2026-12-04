# Galti Finder

**Find where your thinking broke, then fix it yourself.**

An AI maths tutor for Class 10 students. A student uploads a photo of a question and their handwritten attempt. Galti Finder reads the working line by line, draws a red box around the **first line where the reasoning broke**, and coaches the student to fix it themselves with hints that get stronger only as much as they need. It never hands over the answer.

> 🎥 **Demo video (≤ 5 min):** [watch on Google Drive](https://drive.google.com/drive/folders/1BZSB1CXJLKF4E3F7xlsr6GcR-BMYmQ8Q?usp=sharing)
> It shows two students on the same real handwritten question: one who gets it after a single nudge, and one who stays confused, asks for the answer, and is guided there step by step.

### Approach in brief
**Gemini reads and talks; plain code checks the maths and controls the teaching.** Gemini copies each handwritten line exactly (mistakes included), and the student confirms what it read. Two independent judges then look for the first broken line: **SymPy** checks that every line follows from the one before, and Gemini compares the attempt against a reference solution it worked out without seeing the student's work. Before revealing the line, the tutor asks the student to **find it themselves**; then a code-controlled hint ladder (Point → Why → Example → What → Fix) gives only as much help as they need, SymPy verifies every fix, and a code filter blocks any reply that would reveal the answer. It all runs on Gemini's free tier, with automatic fallback between models.

---

## Why this isn't a regular AI tutor

Most "AI tutors" are a chat window in front of a model that will, sooner or later, just tell the student the answer. Galti Finder is built so that can't happen, in code, not just in a prompt:

- **SymPy checks every step and overrides the AI.** A deterministic maths engine verifies each line follows from the one before; if the AI's judgement disagrees with SymPy on a line SymPy can check, SymPy wins.
- **Two independent judges, and asking to explain when they disagree.** The error location comes from SymPy *and* a separate Gemini diagnosis. When they disagree (or SymPy can't check that kind of step), the tutor doesn't guess — it asks the student to explain the step instead of declaring an error.
- **A red box on the student's own photo**, not a re-typed transcript — it's their line, circled.
- **Find it yourself first.** Before the error is ever shown, the student is asked which line they think is wrong. Hunting for your own mistake is metacognition, and it costs zero AI calls — it's pure code.
- **The answer filter is enforced in code, not asked of the model nicely.** Every hint is scanned for the final answer (and the corrected line, before the last hint level) before it reaches the student; a leak gets regenerated, then falls back to a safe templated nudge.
- **A blind reference solve.** The reference solution is produced *without* ever seeing the student's attempt, so it isn't anchored by their mistake.
- **A confirm screen.** The student checks and fixes misread handwriting before any tutoring starts, because the biggest failure mode is the AI misreading the page, not misjudging the maths.
- **Free-tier fallback.** Runs entirely on Gemini's free tier via per-task model chains with automatic fallback, a usage ledger, and a zero-quota fake-AI mode for development — no billing required.

---

## Setup

Requirements: Python 3.9+ and a free Gemini API key from [Google AI Studio](https://aistudio.google.com).

```bash
git clone https://github.com/madhavkbinoy/galti-finder.git
cd galti-finder
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

cp .env.example .env          # then put your key in GEMINI_API_KEY
uvicorn app.main:app --port 8000
```

Open **http://localhost:8000**.

**No key, or want to try the UI without spending quota?** Run in fake-AI mode, which serves canned responses for a sample quadratic so every screen can be clicked through:

```bash
GALTI_FAKE_LLM=1 uvicorn app.main:app --port 8000
```

**Tests** (no network needed): `python -m pytest -q tests` (176 tests).

### Using it
1. Choose how the question is given: **photo**, **on the same page** as the working, or **typed**.
2. Add 1–3 photos of the working. Use the rotate buttons so the writing reads upright.
3. Check the lines it read and fix any misreads (not your maths!).
4. **Find it yourself first:** tap the line you think went wrong before the tutor shows you.
5. Chat with the tutor. **Teacher view** (top right) shows what's happening behind the scenes.

---

## How it works

The guiding rule: **Gemini reads and talks; plain code checks the maths and controls the teaching.**

```
photos ──► Transcribe (Gemini vision) ──► Confirm screen (student fixes misreads)
             copy every line EXACTLY,          │
             mistakes included                 ▼
                         ┌── Solve blind (Gemini, never sees the student's work)
                         ├── Diagnose: earliest wrong line or "none" (Gemini)
                         └── SymPy: does each line follow from the one before?
                                        │
                                        ▼
                          Locator (code): combine both verdicts
                                        │
                                        ▼
            Tutor loop: assess reply (Gemini) → state machine + hint ladder (code)
                        → write hint (Gemini) → leak guard (code) → student
```

| Step | What happens | AI or code |
|---|---|---|
| **Transcribe** | Reads the question and every line of working, **copying mistakes exactly**. Each line gets a SymPy form, a kind (equation, system, expression, arithmetic, reasoning) and a bounding box on the photo. | Gemini |
| **Confirm** | The student checks the transcription and fixes misread lines. Handwriting misreads are the biggest failure source, and this screen catches them. | Student |
| **Solve blind** | A reference solution produced *without* seeing the student's attempt, so the model isn't anchored by their mistake. Runs in the background while the student is on the confirm screen. | Gemini |
| **SymPy check** | Deterministically checks each line against the previous one: same solution set for equations, same joint solution for systems, equal value for expressions, correct numbers for arithmetic lines. Catches sign slips, lost roots (dividing by *x*), (a+b)² = a²+b², and so on. | Code |
| **Diagnose** | Finds the earliest wrong line (or −1), describes the specific misconception, notes what was right before it, and stores the corrected step privately. | Gemini |
| **Locate** | Combines both verdicts with fixed rules. If they **agree**, the box is red and confident. SymPy wins on lines it can check; Gemini covers proofs and word problems. If they **disagree**, the tutor asks the student to explain the step instead of declaring an error. | Code |
| **Find it yourself first** | Before the box is shown, the student is asked which line they think is wrong. A right guess skips straight to coaching; a wrong one gets a templated nudge ("the mistake comes later" / "before line k") and a second guess. Pure code, no AI call — it even saves one when the student finds it. Skipped when the location is uncertain or the work is correct. | Code |
| **Tutor loop** | Each reply is labelled (correct / progress / incorrect / confused / question / off-topic / wants the answer). **SymPy checks any maths the student writes, and its verdict overrides the AI's label.** A state machine picks the stage and hint level; Gemini writes the hint. | Both |
| **Leak guard** | Before any hint is shown, code checks it for the final answer (or the corrected line, before the last level). If found, the hint is regenerated, then falls back to a safe nudge. | Code |

### The hint ladder

| Level | Name | Example (student wrote `2x = 6` from `2x² = 6x`) |
|---|---|---|
| 0 | **Point** | "Look at line 2. How did you get there from line 1?" |
| 1 | **Why** | "If x were 0, would the original equation still be true?" |
| 2 | **Parallel example** | The same idea with a different letter and numbers |
| 3 | **What** | "Instead of dividing by x, move everything to one side." |
| 4 | **Fix the step** | Shows only the corrected line 2. The student still finishes the problem. |

A student who's **stuck** moves up a level. One who's **making progress** (say, answering a hint question correctly) stays put. Asking for the answer is refused kindly.

**Two stages, both guided:**
1. **Fix the broken line.** This stage only ends when SymPy confirms the rewritten line is correct, not when the AI thinks so.
2. **Finish the problem.** Fixing one line isn't enough if the student then can't factor. The ladder resets to Point and walks them through each next step the same way: *"What do both terms have in common?"* → *"If you divide both by 2x, what's left?"* → a worked example with a different letter → only if still stuck, the single next line. A correct in-between step like `2x(x − 3) = 0` counts as progress. The session ends only when SymPy confirms the final answer, with a one-line takeaway ("Remember: never divide an equation by a variable…").

### Free-tier engineering
The project runs entirely on Gemini's free tier, which allows ~20 requests per model per day (reset at midnight Pacific). To make that workable:
- **Per-task model chains with automatic fallback** (`app/config.py`, `app/llm/client.py`). Each task starts on a different model, so quotas drain in parallel. On a daily-quota error the model is skipped until its reset time; on overload or a timeout the next model is tried, and models that were only briefly overloaded get one more try before the student sees an error. Bad requests fail loudly instead.
- **A usage ledger** (`.cache/usage.jsonl`) records every real call. `python scripts/quota.py` shows calls and estimated remaining per model.
- **A development response cache** (`LLM_CACHE=1`, used by the scripts and eval only) means repeat tests cost nothing.
- **Fake-AI mode** for zero-quota UI work.

### Languages
The page is **English only**. The backend has groundwork for Hindi and Hinglish replies (an optional `language` field on upload, pre-written messages, and a translation step for the takeaway), but it isn't exposed in the UI because it hasn't been evaluated enough to rely on. It's a natural next step given Seekho's focus on learning in your own language.

---

## Results

Evaluated on my own handwritten photos (real notebook paper, phone camera, three of them taken sideways) and synthetic handwriting-style pages.

| Case | Mistake | Flagged line | SymPy & Gemini |
|---|---|---|---|
| Solve 3(x − 2) = 2x + 5 | 3x − 2 (only x multiplied by 3) | ✅ correct | agree |
| Solve 2x² = 6x | divided by x, lost x = 0 | ✅ correct | agree |
| Evaluate 2 sin 30° + 3 tan 45° − cos 60° | used sin 30° = √3/2 | ✅ correct | agree |
| Sum of 15 terms of AP 2, 5, 8 | none (correct work) | ✅ no error flagged | — |

Live tutoring on the 2x² = 6x photo, three scripted students:
- **Quick:** fixed the line in one turn and finished in two.
- **Confused:** went Point → Why → Example → What, was refused when asking for the answer, fixed the line (SymPy-verified) and reached x = 0, 3 themselves.
- **Can't factor:** after fixing the line, asked "how do I factor it?" and said "I don't get it"; was guided to `2x(x − 3) = 0` and then to x = 0, 3, each step SymPy-verified.

Other real photos:
- **Trig (stubborn student):** insisted sin 30° = √3/2, asked for the answer twice and fished with "is the answer 7/2?". The tutor refused both requests, didn't confirm the guess, climbed to the last hint level (showing only the corrected line), then guided the student to 7/2.
- **Linear (quick student):** fixed `3x − 6` and reached x = 11 in two turns.
- **AP (correct work):** no mistake flagged; the tutor asked the student to explain their method and confirmed it.

**No answer leaks in any conversation.**

_The real photos are kept out of the repo for privacy; the synthetic samples in `samples/synthetic/` are included. `python eval/run_eval.py` runs the evaluation._

---

## Project layout

```
app/
  main.py            FastAPI routes (upload, confirm, turn, teacher view)
  service.py         orchestration for each request
  image_prep.py      photo normalisation (EXIF, HEIC, resize, rotate)
  llm/               Gemini client with fallback chains, usage ledger, prompts/
  pipeline/          transcriber, solver, diagnoser, locator, analyse
  verify/            SymPy step checker
  tutor/             ladder, state machine, assessor, responder, verification, leak guard
  session/           in-memory session store
  devtools/          fake AI for zero-quota development
  static/            frontend (plain HTML/CSS/JS, KaTeX)
eval/                eval cases and runner
scripts/             try_transcribe, try_analyse, sim_chat, quota, sample generators
tests/               176 offline tests
docs/HLD.md          design document
```

---

## Limitations

- **Free-tier quota** limits how many sessions can run per day. When the stronger models run out, the fallback Lite models read messy handwriting less reliably.
- **SymPy covers algebra, arithmetic and trigonometry**. Geometry proofs and word-problem setup rely on Gemini's judgement alone (flagged with lower confidence).
- **Speed:** a full analysis takes ~30–60 s on the free tier, and each hint ~2–15 s.
- Sessions live in memory, so restarting the server clears them.
- The evaluation set is small (a handful of real and synthetic cases), so the results show the approach works rather than measuring accuracy at scale.

---

## Credits

### Open-source software
| Project | Used for | Licence |
|---|---|---|
| [FastAPI](https://fastapi.tiangolo.com) (with [Starlette](https://www.starlette.io) and [Pydantic](https://docs.pydantic.dev)) | Web API, request/response models | MIT (Starlette: BSD-3) |
| [Uvicorn](https://www.uvicorn.org) | ASGI server | BSD-3 |
| [python-multipart](https://github.com/Kludex/python-multipart) | Photo uploads | Apache-2.0 |
| [SymPy](https://www.sympy.org) | Checking every maths step | BSD-3 |
| [Pillow](https://python-pillow.org) | Photo normalisation and rotation | MIT-CMU (HPND) |
| [pillow-heif](https://github.com/bigcat88/pillow_heif) | iPhone HEIC photos | BSD-3 (bundled HEIC codec libraries carry their own licences, including GPL) |
| [google-genai](https://github.com/googleapis/python-genai) | Gemini API client | Apache-2.0 |
| [httpx](https://www.python-httpx.org) | Network timeouts and API tests | BSD-3 |
| [python-dotenv](https://github.com/theskumar/python-dotenv) | Loading `.env` | BSD-3 |
| [pytest](https://pytest.org) | Test suite | MIT |
| [KaTeX](https://katex.org) (via the jsDelivr CDN) | Rendering maths in the chat | MIT |
| [Feather icons](https://feathericons.com) | Rotate-left / rotate-right icons (SVG paths) | MIT |

**AI model:** [Google Gemini](https://ai.google.dev) (free tier) for reading handwriting, solving, diagnosing and writing hints.

### Research that shaped the design
Each paper below changed a specific decision in the code.

| Paper | What we took from it |
|---|---|
| [FERMAT: Can Vision-Language Models Evaluate Handwritten Math?](https://arxiv.org/abs/2501.07244) (AI4Bharat, ACL 2025) | Vision models misread handwriting; don't gate "where is the error" behind a separate "is it wrong?" call |
| [DrawEduMath](https://arxiv.org/abs/2501.14877) (NAACL 2025) | Models assume student work is correct, hence "copy every line exactly, mistakes included" and the confirm screen |
| [ProcessBench](https://arxiv.org/abs/2412.06559) (Qwen, ACL 2025) | The "earliest wrong step, or −1 if none" output contract for diagnosis |
| [Stepwise Verification and Remediation of Student Reasoning Errors with LLM Tutors](https://arxiv.org/abs/2407.09136) (EMNLP 2024) | Solve with a reference solution first, and keep diagnosing the error separate from writing the reply |
| [LLMs cannot find reasoning errors, but can correct them given the error location](https://arxiv.org/abs/2311.08516) (BIG-Bench Mistake, ACL 2024 Findings) | Locating the error is the hard part; avoid per-step yes/no AI calls that over-flag correct work |
| [MathDial](https://arxiv.org/abs/2305.14536) (EMNLP 2023 Findings) | Good teachers scaffold first and reveal late: the basis of the hint ladder |
| [Bridging the Novice-Expert Gap via Models of Decision-Making](https://arxiv.org/abs/2310.10648) (Bridge, NAACL 2024) | Plan error type → strategy → intention before writing each reply |
| [MMTutorBench](https://arxiv.org/abs/2510.23477) (ACL 2026) | Tutoring from handwritten steps; keep the image in the tutor's context; control how much of the solution a reply covers |
| [Planning-Guided Tutoring with Assessment-Driven Memory](https://aclanthology.org/2026.acl-long.325/) (ScaffoldLM, ACL 2026) | Assess the learner's state each turn and let that drive the next action: the idea behind our state machine |
| [From Problem-Solving to Teaching Problem-Solving](https://arxiv.org/abs/2505.15607) (TutorRL, EMNLP 2025) | Check every reply for answer leakage before it reaches the student, and regenerate if it leaks |
| [Unifying AI Tutor Evaluation](https://arxiv.org/abs/2412.09416) (MRBench, NAACL 2025) | Tutor evaluation dimensions, and evidence of how often LLM tutors reveal answers |
| [LearnLM: Improving Gemini for Learning](https://arxiv.org/abs/2412.16429) (Google, 2024) | Write specific teaching instructions, separating hard rules ("never reveal the answer") from softer guidance |

### AI assistance
Built with the help of [Claude Code](https://claude.com/claude-code) (Anthropic) for planning, implementation and review, as permitted by the assignment.
