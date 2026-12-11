"""Validated outputs for LLM agents. JSON schemas are hand-written for structured outputs
(no numeric bounds or titles, which structured outputs may not accept); pydantic enforces the bounds."""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class SignalOut(BaseModel):
    severity: float = Field(ge=0, le=1)
    signal_type: str = Field(min_length=1, max_length=60)
    step_hint: int = Field(ge=0, le=6)
    rationale: str = Field(max_length=400)


class CoordinatorOut(BaseModel):
    decision: Literal["allow", "step_up", "block"]
    stage_estimate: int = Field(ge=0, le=6)
    predicted_next_step: str = Field(max_length=120)
    evidence_ids: list[str]
    rationale: str = Field(max_length=800)


SIGNAL_SCHEMA = {
    "type": "object",
    "properties": {
        "severity": {"type": "number", "description": "0 = benign, 1 = certain attack"},
        "signal_type": {"type": "string", "description": "short snake_case label"},
        "step_hint": {"type": "integer", "description": "kill-chain step 0-6"},
        "rationale": {"type": "string", "description": "one or two sentences citing evidence"},
    },
    "required": ["severity", "signal_type", "step_hint", "rationale"],
    "additionalProperties": False,
}

COORDINATOR_SCHEMA = {
    "type": "object",
    "properties": {
        "decision": {"type": "string", "enum": ["allow", "step_up", "block"]},
        "stage_estimate": {"type": "integer"},
        "predicted_next_step": {"type": "string"},
        "evidence_ids": {"type": "array", "items": {"type": "string"}},
        "rationale": {"type": "string"},
    },
    "required": ["decision", "stage_estimate", "predicted_next_step", "evidence_ids", "rationale"],
    "additionalProperties": False,
}


class VerifierOut(BaseModel):
    innocent_explanation: str = Field(max_length=500)
    confidence: float = Field(ge=0, le=1)
    recommend: Literal["allow", "step_up", "block"]


VERIFIER_SCHEMA = {
    "type": "object",
    "properties": {
        "innocent_explanation": {"type": "string", "description": "the most plausible legitimate story, or 'none'"},
        "confidence": {"type": "number", "description": "0-1 confidence the activity is the real customer"},
        "recommend": {"type": "string", "enum": ["allow", "step_up", "block"]},
    },
    "required": ["innocent_explanation", "confidence", "recommend"],
    "additionalProperties": False,
}
