# Phase 2 eval results

| id | expected | predicted | mode | source | sympy line | ai line | seconds | correct |
|---|---|---|---|---|---|---|---|---|
| quadratic | 2 | 2 | tutor | agree | 2 | 2 | 18.2 | correct |
| identity_same_page | 2 | 1 | tutor | ai | -1 | 1 | 17.2 | **MISS** |
| linear_two_pages | 2 | - | - | - | - | - | - | QUOTA EXCEEDED (not a pipeline failure) |
| area_arithmetic | 3 | - | - | - | - | - | - | QUOTA EXCEEDED (not a pipeline failure) |
| ap_correct | -1 | - | - | - | - | - | - | QUOTA EXCEEDED (not a pipeline failure) |
| heights_ratio | 1 | - | - | - | - | - | - | QUOTA EXCEEDED (not a pipeline failure) |

## Summary
- 4/6 cases were blocked by the Gemini free-tier daily quota (429 RESOURCE_EXHAUSTED: "Generate content requests per day limit exceeded on Free Tier", limit 20 requests/day on the resolved model), not evaluated. Metrics below are over the 2 case(s) that actually ran.
- Exact-line accuracy (2 cases ran): 1/2 (50%)
- Accuracy on error cases (2): 1/2 (50%)
- SymPy-AI agreement rate (both gave a verdict, 1 cases): 1/1 (100%)
- Mean seconds per case: 17.7s

## Miss explanation: identity_same_page
Predicted line 1 (source=ai, confidence=high) against an expected_line of 2 from BUILD_PLAN 2.8/2.6. This is not a diagnosis error: the transcriber (phase-1 `transcribe.txt`/`transcriber.py`, unchanged in this phase) read the sample's first working line, "LHS = (sinA + cosA)^2", and flagged it as `is_question_restatement` (since the question itself is "Prove (sinA + cosA)^2 = 1 + 2 sinA cosA"), dropping it from the numbered steps. That shifts every subsequent line's index down by one: what BUILD_PLAN assumed would be line 2 (the step that drops the 2*sinA*cosA cross-term) became line 1 of the *actual* transcript handed to the diagnoser and locator. Diagnosis and location on the lines actually produced were correct (`error_description` correctly names the cross-term omission, `source="ai"`, `confidence="high"`, `mode="tutor"`) — the mismatch is purely a line-numbering side effect of a phase-1 transcription judgment call, not a Phase 2 bug. See the open concern about this in the final report.

## Not evaluated: quota exhaustion
`linear_two_pages`, `area_arithmetic`, `ap_correct`, and `heights_ratio` were not evaluated in this run: the Gemini free-tier quota for the resolved model (reported by the API as `gemini-3.6-flash`, the current alias behind `GEMINI_MODEL=gemini-3.5-flash`) is 20 requests/day, and it was exhausted by the acceptance-check `try_analyse` runs (9 calls: 3 cases x 3 calls each) plus this eval re-doing `quadratic` and `identity_same_page` from scratch (6 more calls) before hitting the cap on case 3. `run_eval.py` caught each `LLMError` per BUILD_PLAN's "catches per-case exceptions (records them, continues)" requirement and kept going through all 6 cases; these four rows are quota failures, not pipeline failures, and are reported as such rather than scored. On a day with quota available, `--only linear_two_pages area_arithmetic ap_correct heights_ratio` would complete the remaining cases without re-touching the two already run.
