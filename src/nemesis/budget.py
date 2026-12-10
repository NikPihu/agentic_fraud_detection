"""Call budgets: hard caps and counters for LLM and Meko calls, so a run never silently burns quota."""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field


class BudgetExceeded(RuntimeError):
    pass


@dataclass
class Budget:
    max_llm_calls: int = 400
    max_meko_calls: int = 600
    llm_calls: int = 0
    llm_retries: int = 0
    llm_repairs: int = 0
    llm_fallbacks: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    meko_calls: Counter = field(default_factory=Counter)
    meko_failures: Counter = field(default_factory=Counter)
    cache_hits: int = 0
    price_in_per_m: float = 0.10
    price_out_per_m: float = 0.50

    def charge_llm(self) -> None:
        if self.llm_calls >= self.max_llm_calls:
            raise BudgetExceeded(f"LLM call cap reached ({self.max_llm_calls})")
        self.llm_calls += 1

    def charge_meko(self, tool: str) -> None:
        if sum(self.meko_calls.values()) >= self.max_meko_calls:
            raise BudgetExceeded(f"Meko call cap reached ({self.max_meko_calls})")
        self.meko_calls[tool] += 1

    def cost_usd(self) -> float:
        """Estimate at the model's list price (set by the runner); check the provider's pricing page."""
        return self.input_tokens / 1e6 * self.price_in_per_m + self.output_tokens / 1e6 * self.price_out_per_m

    def summary(self) -> dict:
        return {
            "llm_calls": self.llm_calls,
            "llm_retries": self.llm_retries,
            "llm_repairs": self.llm_repairs,
            "llm_fallbacks_to_rules": self.llm_fallbacks,
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "est_cost_usd_list_price": round(self.cost_usd(), 4),
            "memory_calls_total": sum(self.meko_calls.values()),
            "memory_calls_by_tool": dict(self.meko_calls),
            "memory_failures": dict(self.meko_failures),
            "memory_cache_hits": self.cache_hits,
        }
