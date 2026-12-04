"""Thin re-export: the canned fake now lives in app/devtools/fake_llm.py so the
real server can also use it in GALTI_FAKE_LLM=1 mode (BUILD_PLAN "Phase 4
addendum: fake AI mode"). Kept here so existing test imports
(`from tests.fakes import fake_generate_json, leaking_reply`) keep working.
"""

from app.devtools.fake_llm import (  # noqa: F401
    DIAGNOSE_RESPONSE,
    SOLVE_RESPONSE,
    TRANSCRIBE_RESPONSE,
    fake_generate_json,
    leaking_reply,
)
