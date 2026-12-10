"""Settings from environment / .env. Secret values are never printed."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[2]
load_dotenv(ROOT / ".env")

DATAPACKS = {
    "signals": "rta-signals",
    "patterns": "rta-patterns",
    "playbooks": "rta-playbooks",
    "red": "rta-red",
    "sandbox": "rta-sandbox",
}


@dataclass
class Settings:
    meko_api_key: str = os.getenv("MEKO_API_KEY", "")
    meko_url: str = os.getenv("MEKO_MCP_URL", "https://mcp.mekodata.ai/mcp")
    llm_provider: str = os.getenv("RTA_LLM_PROVIDER", "fake")
    aws_region: str = os.getenv("AWS_REGION", "us-east-1")
    channel_model: str = os.getenv("RTA_CHANNEL_MODEL", "anthropic.claude-haiku-5-5")
    coordinator_model: str = os.getenv("RTA_COORDINATOR_MODEL", "anthropic.claude-haiku-5-5")
    max_llm_calls: int = int(os.getenv("RTA_MAX_LLM_CALLS", "400"))
    max_meko_calls: int = int(os.getenv("RTA_MAX_MEKO_CALLS", "600"))

    def presence(self) -> dict[str, bool]:
        """Which secrets are set - never their values."""
        return {
            "MEKO_API_KEY": bool(self.meko_api_key),
            "AWS_BEARER_TOKEN_BEDROCK": bool(os.getenv("AWS_BEARER_TOKEN_BEDROCK")),
            "AWS_ACCESS_KEY_ID or profile": bool(os.getenv("AWS_ACCESS_KEY_ID") or os.getenv("AWS_PROFILE")
                                                  or (Path.home() / ".aws" / "credentials").exists()),
            "ANTHROPIC_API_KEY": bool(os.getenv("ANTHROPIC_API_KEY")),
        }
