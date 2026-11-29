"""Runtime configuration, read from environment variables (and a .env file at the repo root)."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

REPO_ROOT = Path(__file__).resolve().parents[2]
load_dotenv(REPO_ROOT / ".env")

DEFAULT_USD_TO_INR = 88.0  # finance's planning rate


def usd_to_inr() -> float:
    """USD to INR for cost reporting. LEDGERLINE_USD_TO_INR overrides the planning rate (issue 28)."""
    return float(os.getenv("LEDGERLINE_USD_TO_INR", DEFAULT_USD_TO_INR))


USD_TO_INR = DEFAULT_USD_TO_INR  # kept for old imports; use usd_to_inr()


def setup_logging() -> None:
    """LEDGERLINE_LOG_LEVEL=INFO shows every routing step; the default WARNING shows only conflicts."""
    import logging

    logging.basicConfig(
        level=os.getenv("LEDGERLINE_LOG_LEVEL", "WARNING").upper(),
        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
    )


@dataclass(frozen=True)
class Settings:
    llm_provider: str
    llm_model: str
    anthropic_api_key: str | None
    openai_base_url: str
    openai_api_key: str | None
    db_path: str
    data_dir: Path
    docs_dir: Path
    users_file: Path


def get_settings() -> Settings:
    return Settings(
        llm_provider=os.getenv("LLM_PROVIDER", "anthropic"),
        llm_model=os.getenv("LLM_MODEL", "claude-opus-5-5"),
        anthropic_api_key=os.getenv("ANTHROPIC_API_KEY"),
        openai_base_url=os.getenv("OPENAI_BASE_URL", "https://api.openai.com/v1"),
        openai_api_key=os.getenv("OPENAI_API_KEY"),
        db_path=os.getenv("LEDGERLINE_DB", str(REPO_ROOT / "backend" / "ledgerline.db")),
        data_dir=Path(os.getenv("LEDGERLINE_DATA", str(REPO_ROOT / "data"))),
        docs_dir=REPO_ROOT / "docs",
        # Who may use the API: token -> user, role and org. See backend/users.dev.json (development only).
        users_file=Path(os.getenv("LEDGERLINE_USERS_FILE", str(REPO_ROOT / "backend" / "users.dev.json"))),
    )
