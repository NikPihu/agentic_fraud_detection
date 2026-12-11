"""LLM access with a strict call budget.

- SDK retries: max_retries=1 (rate limit / connection / 5xx only; the SDK never retries 4xx validation errors).
- Malformed or invalid output: ONE repair attempt, then return None so the caller falls back to rules.
- stop_reason is checked before content is read.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel, ValidationError

from ..budget import Budget


@dataclass
class LLMResult:
    data: BaseModel
    input_tokens: int
    output_tokens: int
    model: str


class FakeLLM:
    """No network. Agents use their deterministic heuristic path (identical to the rule fallback).

    `damp` simulates a lenient LLM offline: channel severities are lowered by up to `damp`, but never below
    what the guardrail lets a real LLM do (tier-0 score minus 0.15). Used to reproduce LLM-run misses for free.
    """

    is_fake = True

    def __init__(self, damp: float = 0.0):
        self.damp = damp

    def structured(self, *a, **kw) -> LLMResult | None:  # pragma: no cover - never called
        return None


class ClaudeLLM:
    is_fake = False

    def __init__(self, provider: str, budget: Budget, aws_region: str = "us-east-1"):
        import anthropic

        self._anthropic = anthropic
        self.budget = budget
        if provider == "bedrock":
            self.client = anthropic.AnthropicBedrockMantle(aws_region=aws_region, max_retries=1)
        elif provider == "anthropic":
            self.client = anthropic.Anthropic(max_retries=1)
        else:
            raise ValueError(f"unknown provider {provider}")
        self.errors: list[str] = []

    def _call(self, model, system, messages, schema, effort, max_tokens):
        self.budget.charge_llm()
        resp = self.client.messages.create(
            model=model, max_tokens=max_tokens, system=system, messages=messages,
            output_config={"effort": effort, "format": {"type": "json_schema", "schema": schema}},
        )
        self.budget.input_tokens += resp.usage.input_tokens
        self.budget.output_tokens += resp.usage.output_tokens
        return resp

    def structured(self, *, model: str, system: str, user: str, schema: dict, out_model: type[BaseModel],
                   effort: str = "low", max_tokens: int = 2048) -> LLMResult | None:
        messages: list[dict[str, Any]] = [{"role": "user", "content": user}]
        tin = tout = 0
        for attempt in range(2):  # first try + at most one repair
            try:
                resp = self._call(model, system, messages, schema, effort, max_tokens)
            except self._anthropic.APIError as exc:
                self.errors.append(f"{type(exc).__name__}: {str(exc)[:200]}")
                self.budget.llm_fallbacks += 1
                return None
            tin += resp.usage.input_tokens
            tout += resp.usage.output_tokens
            if resp.stop_reason in ("refusal", "max_tokens"):
                self.errors.append(f"stop_reason={resp.stop_reason}")
                self.budget.llm_fallbacks += 1
                return None
            text = next((b.text for b in resp.content if b.type == "text"), "")
            try:
                return LLMResult(out_model.model_validate(json.loads(text)), tin, tout, model)
            except (json.JSONDecodeError, ValidationError) as exc:
                if attempt == 1:
                    break
                self.budget.llm_repairs += 1
                messages += [{"role": "assistant", "content": text},
                             {"role": "user", "content": f"That output was invalid: {str(exc)[:300]}. "
                                                         "Return corrected JSON only."}]
        self.budget.llm_fallbacks += 1
        return None


def _extract_json(text: str) -> Any:
    """Models without native structured output may wrap JSON in prose or ``` fences: take the outermost object."""
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        raise json.JSONDecodeError("no JSON object found", text, 0)
    return json.loads(text[start:end + 1])


class ConverseLLM:
    """Any Bedrock model through the Converse API (default: OpenAI gpt-oss-120b).

    Same call policy as ClaudeLLM: botocore max_attempts=2 (= 1 retry, throttling/transient only),
    one repair for invalid JSON, then rule fallback. Auth: AWS_BEARER_TOKEN_BEDROCK or normal AWS credentials.
    """

    is_fake = False

    def __init__(self, budget: Budget, aws_region: str = "us-east-1"):
        import boto3
        from botocore.config import Config
        from botocore.exceptions import BotoCoreError, ClientError

        self._errors_t = (BotoCoreError, ClientError)
        self.budget = budget
        self.client = boto3.client("bedrock-runtime", region_name=aws_region, config=Config(
            retries={"max_attempts": 2, "mode": "standard"}, read_timeout=120, connect_timeout=10))
        self.errors: list[str] = []
        self._effort_supported = True

    def _call(self, model, system, messages, effort, max_tokens):
        self.budget.charge_llm()
        kw: dict[str, Any] = dict(modelId=model, system=[{"text": system}], messages=messages,
                                  inferenceConfig={"maxTokens": max_tokens})
        if self._effort_supported and model.startswith("openai.gpt-oss"):
            kw["additionalModelRequestFields"] = {"reasoning_effort": effort}
        resp = self.client.converse(**kw)
        u = resp.get("usage", {})
        self.budget.input_tokens += u.get("inputTokens", 0)
        self.budget.output_tokens += u.get("outputTokens", 0)
        return resp

    def structured(self, *, model: str, system: str, user: str, schema: dict, out_model: type[BaseModel],
                   effort: str = "low", max_tokens: int = 2048) -> LLMResult | None:
        system = (f"{system}\n\nRespond with ONLY one JSON object (no prose, no code fences) matching this "
                  f"JSON schema:\n{json.dumps(schema)}")
        messages: list[dict[str, Any]] = [{"role": "user", "content": [{"text": user}]}]
        tin = tout = 0
        for attempt in range(2):  # first try + at most one repair
            try:
                resp = self._call(model, system, messages, effort, max_tokens)
            except self._errors_t as exc:
                msg = str(exc)
                if self._effort_supported and "reasoning_effort" in msg:
                    self._effort_supported = False  # model rejected the field: drop it for the rest of the run
                self.errors.append(f"{type(exc).__name__}: {msg[:200]}")
                self.budget.llm_fallbacks += 1
                return None
            u = resp.get("usage", {})
            tin += u.get("inputTokens", 0)
            tout += u.get("outputTokens", 0)
            stop = resp.get("stopReason")
            if stop not in ("end_turn", "stop_sequence"):
                self.errors.append(f"stopReason={stop}")
                self.budget.llm_fallbacks += 1
                return None
            blocks = resp["output"]["message"]["content"]
            text = "".join(b.get("text", "") for b in blocks)  # reasoningContent blocks are skipped
            try:
                return LLMResult(out_model.model_validate(_extract_json(text)), tin, tout, model)
            except (json.JSONDecodeError, ValidationError) as exc:
                if attempt == 1:
                    break
                self.budget.llm_repairs += 1
                messages += [{"role": "assistant", "content": [{"text": text or "(empty)"}]},
                             {"role": "user", "content": [{"text": f"That output was invalid: {str(exc)[:300]}. "
                                                                   "Return corrected JSON only."}]}]
        self.errors.append("invalid JSON after one repair")
        self.budget.llm_fallbacks += 1
        return None


# list prices per million tokens (input, output) for the run summary's cost estimate; check the pricing page
PRICES = {"openai.gpt-oss-120b": (0.15, 0.60), "openai.gpt-oss-20b": (0.07, 0.30), "anthropic.claude-haiku": (0.10, 0.50),
          "claude-haiku": (0.10, 0.50)}


def price_for(model: str) -> tuple[float, float]:
    return next((p for k, p in PRICES.items() if model.startswith(k)), (0.10, 0.50))


def make_llm(provider: str, budget: Budget, aws_region: str, fake_damp: float = 0.0):
    if provider == "fake":
        return FakeLLM(fake_damp)
    if provider == "converse":
        return ConverseLLM(budget, aws_region)
    return ClaudeLLM(provider, budget, aws_region)
