"""Settings, read once from the environment (.env in the project root)."""

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")


@dataclass(frozen=True)
class Settings:
    gemini_api_key: str
    model: str            # reading, solving, diagnosing, tutoring
    light_model: str      # small classification calls
    max_working_pages: int = 3
    image_max_side: int = 1600
    llm_retries: int = 3


settings = Settings(
    gemini_api_key=os.getenv("GEMINI_API_KEY", ""),
    model=os.getenv("GEMINI_MODEL", "gemini-3.5-flash"),
    light_model=os.getenv("GEMINI_LIGHT_MODEL", "gemini-3.5-flash-lite"),
)
