"""Tickets every new demo company starts with (data/seed_tickets.json), so the inbox has more than AI tickets."""

import json
from datetime import UTC, datetime, timedelta
from functools import lru_cache
from pathlib import Path
from typing import Any

from app.tools.actions import assign_ticket, create_ticket
from app.tools.stores import TicketStore

SEED_FILE = Path(__file__).resolve().parents[2] / "data" / "seed_tickets.json"


@lru_cache
def _seed_rows() -> tuple[dict[str, Any], ...]:
    return tuple(json.loads(SEED_FILE.read_text())["tickets"])


def seed_inbox(tickets: TicketStore, now: datetime | None = None) -> None:
    clock = now or datetime.now(UTC)
    for i, row in enumerate(_seed_rows()):
        result = create_ticket(
            tickets, user_id=row["user_id"], summary=row["summary"], reason=row["reason"],
            priority=row["priority"], team=row["team"], issue_key=f"seed:{i}", packet={}, source=row["source"],
            now=clock - timedelta(minutes=row["minutes_ago"]))
        if row.get("owner"):
            assign_ticket(tickets, ticket_id=result.data["ticket_id"], owner=row["owner"])
