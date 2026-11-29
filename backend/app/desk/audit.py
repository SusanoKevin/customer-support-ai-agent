"""Every console action, allowed or refused, for the admin (log P21).

A log that only shows what happened cannot prove what was prevented, so denials are recorded too.
"""

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Protocol

MAX_EVENTS = 2000  # per workspace, so a busy sandbox cannot grow memory without bound


@dataclass(frozen=True)
class AuditEvent:
    at: datetime
    actor: str
    role: str
    action: str
    target: str
    allowed: bool = True
    detail: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {"at": self.at.isoformat(), "actor": self.actor, "role": self.role, "action": self.action,
                "target": self.target, "allowed": self.allowed, "detail": self.detail}


class AuditLog(Protocol):
    def record(self, *, at: datetime, actor: str, role: str, action: str, target: str, allowed: bool = True,
               detail: str = "") -> AuditEvent: ...

    def recent(self, limit: int) -> tuple[AuditEvent, ...]: ...


class InMemoryAuditLog:
    def __init__(self) -> None:
        self._events: tuple[AuditEvent, ...] = ()

    def record(self, *, at: datetime, actor: str, role: str, action: str, target: str, allowed: bool = True,
               detail: str = "") -> AuditEvent:
        event = AuditEvent(at=at, actor=actor, role=role, action=action, target=target, allowed=allowed,
                           detail=detail)
        self._events = (*self._events, event)[-MAX_EVENTS:]
        return event

    def recent(self, limit: int) -> tuple[AuditEvent, ...]:
        return tuple(reversed(self._events[-limit:]))
