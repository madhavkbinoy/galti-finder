"""Settings, read once from the environment (.env in the project root)."""

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")

# The free tier gives each model its own small daily quota, so every task gets
# an ordered chain of models to fall back through, and different tasks start
# on different models so the quotas drain in parallel rather than together.
# Reordered in 3d from live-run 503 rates: transcribe/diagnose/solve now each
# start on a different model instead of sharing one HEAVY chain, so a model
# having a bad day doesn't stall two or three tasks at once.
# gemini-3.7-flash comes last: in every live run it hung until the timeout.
HEAVY = ["gemini-3-flash-preview", "gemini-3.5-flash", "gemini-3.5-flash-lite", "gemini-3.7-flash"]
DEFAULT_CHAINS = {
    "transcribe": ["gemini-3-flash-preview", "gemini-3.5-flash", "gemini-3.7-flash", "gemini-3.5-flash-lite"],
    "diagnose":   ["gemini-3.5-flash", "gemini-3-flash-preview", "gemini-3.5-flash-lite", "gemini-3.7-flash"],
    "solve":      ["gemini-3-flash-preview", "gemini-3.5-flash", "gemini-3.5-flash-lite", "gemini-3.7-flash"],
    "assess":     ["gemini-3.1-flash-lite", "gemini-flash-lite-latest", "gemini-3.1-flash-lite-preview", "gemini-3.5-flash-lite"],
    "reply":      ["gemini-3.1-flash-lite-preview", "gemini-3.5-flash-lite", "gemini-flash-lite-latest", "gemini-3-flash-preview"],
}


# Seconds before a hung model is abandoned for the next one in the chain.
QUICK_TASK_TIMEOUTS = {"assess": 20, "reply": 25, "translate": 20, "solve": 45, "diagnose": 45}


def _load_chains() -> Dict[str, List[str]]:
    """Each task's chain can be overridden with GEMINI_CHAIN_<TASK>=model,model,..."""
    chains = {}
    for task, default_chain in DEFAULT_CHAINS.items():
        override = os.getenv(f"GEMINI_CHAIN_{task.upper()}")
        chains[task] = [name.strip() for name in override.split(",")] if override else list(default_chain)
    return chains


@dataclass(frozen=True)
class Settings:
    gemini_api_key: str
    chains: Dict[str, List[str]]
    max_working_pages: int = 3
    image_max_side: int = 1600
    call_timeout_s: int = 90

    def timeout_for(self, task: str) -> int:
        """Short chat calls give up quickly on a hung model and fall back;
        reading photos and diagnosing genuinely take longer."""
        return QUICK_TASK_TIMEOUTS.get(task, self.call_timeout_s)
    # "Find it yourself first" (BUILD_PLAN "Phase 5b"): before revealing the
    # red box, the tutor asks the student to guess the broken line. A pure,
    # no-AI stage, but it changes the start of every session, so it ships
    # behind a switch for an instant demo rollback (GALTI_SPOT_FIRST=0).
    spot_first: bool = True

    def chain_for(self, task: str, light: bool = False) -> List[str]:
        """The model chain for a task; an unknown task falls back to the
        light (assess) chain or the full HEAVY chain."""
        if task in self.chains:
            return self.chains[task]
        return self.chains["assess"] if light else HEAVY


settings = Settings(
    gemini_api_key=os.getenv("GEMINI_API_KEY", ""),
    chains=_load_chains(),
    spot_first=os.getenv("GALTI_SPOT_FIRST", "1") != "0",
)
