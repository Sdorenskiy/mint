"""Minimal contract for optional agent integrations; no UI or provider dependency."""
from __future__ import annotations

from dataclasses import dataclass
from threading import Event
from typing import Protocol


@dataclass(frozen=True)
class AgentUsage:
    input: int
    output: int
    reasoning: int
    cache_read: int
    cache_write: int


@dataclass(frozen=True)
class AgentResult:
    text: str
    usage: AgentUsage
    elapsed_ms: int
    session_id: str


class AgentBackend(Protocol):
    def run(self, prompt: str, *, timeout: float | None = None,
            cancel: Event | None = None, session_id: str | None = None) -> AgentResult:
        """Run one request in a new or explicitly identified session; no automatic retry."""
        ...
