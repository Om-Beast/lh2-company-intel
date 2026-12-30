"""All settings come from environment variables, so no secret ever lives in the code."""

from __future__ import annotations

import base64
import json
import os
from dataclasses import dataclass, field

BOT_NAME = "data-partner-agent"


def _env(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


def _int(name: str, default: int) -> int:
    try:
        return int(_env(name, str(default)))
    except ValueError:
        return default


@dataclass
class Settings:
    database_url: str = field(default_factory=lambda: _env("DATABASE_URL", "sqlite:///./local.db"))

    # Google Sheet
    sheet_id: str = field(default_factory=lambda: _env("SHEET_ID"))
    sheet_tab: str = field(default_factory=lambda: _env("SHEET_TAB", "Companies"))
    google_sa_json: str = field(default_factory=lambda: _env("GOOGLE_SERVICE_ACCOUNT_JSON"))

    # "provider:model" in order of preference. Free quotas are per model, so each entry is a separate budget.
    llm_chain: list[str] = field(
        default_factory=lambda: [
            p.strip()
            for p in _env(
                "LLM_CHAIN", "groq:openai/gpt-oss-120b,gemini:gemini-3.8-flash,groq:qwen/qwen3.8-27b"
            ).split(",")
            if p.strip()
        ]
    )
    groq_api_key: str = field(default_factory=lambda: _env("GROQ_API_KEY"))
    gemini_api_key: str = field(default_factory=lambda: _env("GEMINI_API_KEY"))
    prompt_version: str = field(default_factory=lambda: _env("PROMPT_VERSION", "v2"))

    # Pipeline behaviour
    max_companies_per_run: int = field(default_factory=lambda: _int("MAX_COMPANIES_PER_RUN", 30))
    batch_size: int = field(default_factory=lambda: _int("BATCH_SIZE", 6))
    max_run_minutes: int = field(default_factory=lambda: _int("MAX_RUN_MINUTES", 20))
    concurrency: int = field(default_factory=lambda: _int("CONCURRENCY", 3))
    recheck_days: int = field(default_factory=lambda: _int("RECHECK_DAYS", 7))
    page_timeout_ms: int = field(default_factory=lambda: _int("PAGE_TIMEOUT_MS", 20000))
    http_timeout_s: int = field(default_factory=lambda: _int("HTTP_TIMEOUT_S", 15))
    use_browser: bool = field(default_factory=lambda: _env("USE_BROWSER", "1") not in ("0", "false", "no"))
    chromium_path: str = field(default_factory=lambda: _env("CHROMIUM_PATH"))  # optional: use a local Chrome

    # API + triggering
    api_key: str = field(default_factory=lambda: _env("API_KEY"))
    submits_per_hour: int = field(default_factory=lambda: _int("SUBMITS_PER_HOUR", 20))  # public "try it" box
    allow_private_hosts: bool = field(default_factory=lambda: _env("ALLOW_PRIVATE_HOSTS") == "1")  # local tests only
    github_repo: str = field(default_factory=lambda: _env("GITHUB_REPO"))  # e.g. Om-Beast/lh2-company-intel
    github_dispatch_token: str = field(default_factory=lambda: _env("GITHUB_DISPATCH_TOKEN"))
    github_token: str = field(default_factory=lambda: _env("GITHUB_TOKEN"))  # optional, raises GitHub API limits

    # Says plainly who is calling and where to complain, which Wikimedia also asks for.
    user_agent: str = (
        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/143.0.0.0 Safari/537.36 "
        f"{BOT_NAME}/1.0 (+https://github.com/Om-Beast/lh2-company-intel)"
    )

    def service_account_info(self) -> dict:
        """Accepts the service-account key as raw JSON or as base64 of the JSON."""
        raw = self.google_sa_json
        if not raw:
            raise RuntimeError("GOOGLE_SERVICE_ACCOUNT_JSON is not set")
        if not raw.lstrip().startswith("{"):
            raw = base64.b64decode(raw).decode()
        return json.loads(raw)


settings = Settings()
