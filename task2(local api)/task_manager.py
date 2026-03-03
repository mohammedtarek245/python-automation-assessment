"""
task_manager.py
In memory task store with concurrency safe access.
"""

import asyncio
import uuid
from datetime import datetime, timezone
from typing import Optional


# In-memory store: {task_id: TaskRecord}
_store: dict[str, dict] = {}
_lock = asyncio.Lock()


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


async def create_task(config: dict) -> str:
    """Create a new task record and return its ID."""
    task_id = str(uuid.uuid4())
    async with _lock:
        _store[task_id] = {
            "task_id": task_id,
            "status": "pending",
            "config": config,
            "result": None,
            "created_at": _now_iso(),
            "updated_at": _now_iso(),
        }
    return task_id


async def get_task(task_id: str) -> Optional[dict]:
    """Return task record or None if not found."""
    async with _lock:
        return _store.get(task_id)


async def update_task(task_id: str, status: str, result: Optional[dict] = None) -> None:
    """Update task status and optional result payload."""
    async with _lock:
        if task_id in _store:
            _store[task_id]["status"] = status
            _store[task_id]["updated_at"] = _now_iso()
            if result is not None:
                _store[task_id]["result"] = result