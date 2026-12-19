"""Bounded, ordered CUDA batches. Only the failed slice is retried.

The callback must return all outputs for a slice without publishing events. Tracking,
motion, fusion and persistence only see the final successful results.
"""

from __future__ import annotations
from collections.abc import Callable


def is_oom(exc):
    text = str(exc).lower()
    return (
        isinstance(exc, MemoryError)
        or type(exc).__name__ == "OutOfMemoryError"
        or any(
            term in text
            for term in (
                "out of memory",
                "out_of_memory",
                "alloc_failed",
                "allocation failed",
                "insufficient memory",
            )
        )
    )


def available_memory(torch):
    # A cached tensor block is reusable by this process, but not counted as driver free.
    free, _ = torch.cuda.mem_get_info()
    cached = max(0, torch.cuda.memory_reserved() - torch.cuda.memory_allocated())
    return (free + cached) // 2**20


class BatchPlan:
    def __init__(self, requested, enabled=True):
        self.requested = requested
        self.limit = requested if enabled else 1
        self.peak = 0
        self.batches = 0
        self.reductions = 0
        self.reason = None
        self.enabled = enabled
        self.gate: Callable | None = None

    def _lower(self, reason):
        self.limit = max(1, self.limit // 2)
        self.reductions += 1
        self.reason = reason

    def fit(self, available, count, per_item=76):
        while self.limit > 1 and available < 512 + min(count, self.limit) * per_item:
            self._lower("cuda_memory_low")

    def status(self):
        return dict(
            batch_requested=self.requested,
            batch_limit=self.limit,
            batch_peak=self.peak,
            batch_runs=self.batches,
            batch_reductions=self.reductions,
            batch_reason=self.reason,
        )

    def map(self, items, operation, torch, on_cpu, *, per_item=76, count_runs=False):
        out = []
        while len(out) < len(items):
            if self.gate:
                self.gate()
            left = len(items) - len(out)
            reason = None
            try:
                if self.enabled and self.limit > 1:
                    self.fit(available_memory(torch), left, per_item)
                n = min(self.limit, left)
                results = operation(items[len(out) : len(out) + n])
                if len(results) != n:
                    raise ValueError("Incomplete inference result")
                if count_runs and self.enabled:
                    self.peak = max(self.peak, n)
                    self.batches += 1
                out.extend(results)
                continue
            except (MemoryError, RuntimeError, OSError) as exc:
                if not self.enabled:
                    raise
                reason = "cuda_oom" if is_oom(exc) else "cuda_failed"
            # Leave the exception scope before freeing cached blocks, so traceback
            # references cannot keep the temporary GPU tensors alive on retry.
            try:
                torch.cuda.empty_cache()
            except (OSError, RuntimeError):
                pass
            if reason == "cuda_oom" and self.limit > 1:
                self._lower(reason)
                continue
            self.limit = 1
            self.enabled = False
            self.reason = reason
            on_cpu(reason)
        return out
