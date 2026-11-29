"""Who can do what in Support Desk. Checked in code on every console action, never by the model.

The demo has no sign-in (each visitor has their own sandbox, PLAN.md decision 3), so the role is chosen in
the UI; in a real deployment it comes from the host CRM's sign-in (log L39).
"""

from types import MappingProxyType
from typing import Literal

Role = Literal["agent", "approver", "lead", "admin"]
Action = Literal["reply", "note", "assign", "take_over", "resolve", "decide_refund", "request_approval", "pause_ai",
                 "view_audit"]

ROLES: MappingProxyType[Role, str] = MappingProxyType({
    "agent": "Support agent", "approver": "Billing approver", "lead": "Team lead", "admin": "Admin",
})
# Most a role may refund on one ticket. None = no limit. Agents and admins decide no refunds at all.
APPROVAL_LIMITS_USD: MappingProxyType[Role, float | None] = MappingProxyType({
    "agent": 0.0, "approver": 500.0, "lead": None, "admin": 0.0,
})
_ALLOWED: MappingProxyType[Role, frozenset[Action]] = MappingProxyType({
    "agent": frozenset({"reply", "note", "assign", "take_over", "resolve", "request_approval"}),
    "approver": frozenset({"reply", "note", "assign", "take_over", "resolve", "decide_refund", "request_approval"}),
    "lead": frozenset({"reply", "note", "assign", "take_over", "resolve", "decide_refund", "request_approval",
                       "pause_ai", "view_audit"}),
    "admin": frozenset({"note", "assign", "pause_ai", "view_audit"}),
})


def can(role: Role, action: Action) -> bool:
    return action in _ALLOWED.get(role, frozenset())
