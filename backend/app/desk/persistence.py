"""Keeps each visitor's demo company and chats across server restarts (PLAN.md phase 3).

The in-memory stores stay the working copy. A request first loads the visitor's company from storage if this
process has not seen it (`ensure_loaded`), and saves it afterwards (`save_workspace`), as JSON snapshots in one
table. Render's free instance sleeps after about 15 minutes idle, which used to wipe every demo. Single
instance only, like the rest of the demo state (L12).
"""

import json
from typing import Any, Protocol

from psycopg.types.json import Jsonb
from psycopg_pool import AsyncConnectionPool

from app.desk.snapshots import (
    restore_session, restore_transcript, restore_workspace, snapshot_session, snapshot_transcript, snapshot_workspace,
)

Row = tuple[str, str, str, dict[str, Any]]  # kind, key, workspace_id, data
MAX_TRANSCRIPTS = 10_000


class Persistence(Protocol):
    async def load(self, workspace_id: str) -> list[tuple[str, dict[str, Any]]]: ...

    async def save(self, rows: list[Row]) -> None: ...


class MemoryPersistence:
    """For tests: behaves like the table, survives a "restart" (a new app sharing this object)."""

    def __init__(self) -> None:
        self._rows: dict[tuple[str, str], tuple[str, str]] = {}

    async def load(self, workspace_id: str) -> list[tuple[str, dict[str, Any]]]:
        return [(kind, json.loads(data)) for (kind, key), (ws, data) in self._rows.items()
                if (kind == "workspace" and key == workspace_id) or (kind != "workspace" and ws == workspace_id)]

    async def save(self, rows: list[Row]) -> None:
        self._rows = {**self._rows, **{(kind, key): (ws, json.dumps(data)) for kind, key, ws, data in rows}}


class PgPersistence:
    def __init__(self, pool: AsyncConnectionPool) -> None:
        self._pool = pool

    async def load(self, workspace_id: str) -> list[tuple[str, dict[str, Any]]]:
        async with self._pool.connection() as conn:
            cur = await conn.execute(
                "select kind, data from desk_snapshots"
                " where (kind = 'workspace' and key = %s) or (kind <> 'workspace' and workspace_id = %s)",
                (workspace_id, workspace_id))
            return [(kind, data) for kind, data in await cur.fetchall()]

    async def save(self, rows: list[Row]) -> None:
        async with self._pool.connection() as conn, conn.cursor() as cur:
            await cur.executemany(
                "insert into desk_snapshots (kind, key, workspace_id, data, updated_at) values (%s, %s, %s, %s, now())"
                " on conflict (kind, key) do update"
                " set data = excluded.data, workspace_id = excluded.workspace_id, updated_at = now()",
                [(kind, key, ws, Jsonb(data)) for kind, key, ws, data in rows])


async def ensure_loaded(deps: Any, workspace_id: str) -> None:
    """Before any store use in a request: bring back the company and its chats if this process lost them."""
    if deps.persistence is None or deps.workspaces is None or deps.workspaces.has(workspace_id):
        return
    rows = await deps.persistence.load(workspace_id)
    company = next((data for kind, data in rows if kind == "workspace"), None)
    if company is None:
        return  # a new visitor: stores_for seeds a fresh company
    deps.workspaces.put(workspace_id, restore_workspace(company))
    for kind, data in rows:
        if kind == "session":
            deps.sessions.save(restore_session(data))
        elif kind == "transcript":
            deps.transcripts.load(restore_transcript(data))


async def save_workspace(deps: Any, workspace_id: str) -> None:
    if deps.persistence is None or deps.workspaces is None:
        return
    rows: list[Row] = [("workspace", workspace_id, workspace_id, snapshot_workspace(deps.workspaces.stores_for(workspace_id)))]
    for transcript in deps.transcripts.recent(MAX_TRANSCRIPTS):
        if transcript.workspace_id != workspace_id:
            continue
        rows.append(("transcript", transcript.session_id, workspace_id, snapshot_transcript(transcript)))
        state = deps.sessions.get(transcript.session_id)
        if state is not None:
            rows.append(("session", transcript.session_id, workspace_id, snapshot_session(state)))
    await deps.persistence.save(rows)
