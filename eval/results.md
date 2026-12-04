# Phase 2 eval results

| id | expected | predicted | mode | source | sympy line | ai line | seconds | correct |
|---|---|---|---|---|---|---|---|---|
| real_q1 | 1 | 1 | tutor | agree | 1 | 1 | 0.0 | correct |
| real_q2 | 2 | 2 | tutor | agree | 2 | 2 | 0.0 | correct |
| real_q3 | -1 | ERROR | - | - | - | - | - | **Gemini error 504: Deadline expired before operation could complete.** |
| real_q4 | None | 2 | tutor | agree | 2 | 2 | 74.5 | correct |

## Summary
- Exact-line accuracy (3 cases ran): 3/3 (100%)
- Accuracy on error cases (3): 3/3 (100%)
- SymPy-AI agreement rate (both gave a verdict, 3 cases): 3/3 (100%)
- Mean seconds per case: 24.8s
