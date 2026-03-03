"""
main.py
FastAPI application — Recaptcha V3 solving orchestration layer.
"""

import asyncio
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Query
from pydantic import BaseModel, Field

import task_manager
from solver_wrapper import execute_task

# Logging 
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("api")

# Background task registry 
_running_tasks: dict[str, asyncio.Task] = {}


@asynccontextmanager
async def lifespan(_app: FastAPI):
    """Cancel any lingering background tasks on shutdown."""
    yield
    for task_id, bg_task in list(_running_tasks.items()):
        if not bg_task.done():
            bg_task.cancel()
            logger.info("Cancelled orphan task %s on shutdown", task_id)


app = FastAPI(
    title="Recaptcha V3 Solver API",
    version="1.0.0",
    lifespan=lifespan,
)



# Request / Response schemas

class SolveRequest(BaseModel):
    """Input payload for POST /recaptcha/in."""
    site_url: str = Field(..., description="Target site URL containing the Recaptcha.")
    site_key: str = Field(..., description="Recaptcha V3 site key.")
    action: str = Field(default="submit", description="Recaptcha action token label.")
    proxy: str | None = Field(
        default=None,
        description="Optional override proxy in IP:Port:User:Pass format.",
    )

class TaskCreatedResponse(BaseModel):
    task_id: str
    status: str


class TaskResultResponse(BaseModel):
    task_id: str
    status: str
    score: float | None = None
    token: str | None = None
    proxy: str | None = None
    error: str | None = None

# Endpoints

@app.post(
    "/recaptcha/in",
    response_model=TaskCreatedResponse,
    status_code=202,
    summary="Submit a new solving task",
)
async def recaptcha_in(body: SolveRequest) -> TaskCreatedResponse:
    """
    Accept solver inputs, create a task, launch the solver asynchronously,
    and immediately return the TaskID.
    """
    config = body.model_dump(exclude_none=True)
    task_id = await task_manager.create_task(config)

    # Schedule the solver without blocking the response.
    bg = asyncio.create_task(execute_task(task_id, config))
    _running_tasks[task_id] = bg

    # Clean up the registry entry when the task finishes.
    bg.add_done_callback(lambda _: _running_tasks.pop(task_id, None))

    logger.info("Task %s created for site=%s", task_id, body.site_url)
    return TaskCreatedResponse(task_id=task_id, status="processing")


@app.get(
    "/recaptcha/res",
    response_model=TaskResultResponse,
    summary="Retrieve solving result by TaskID",
)
async def recaptcha_res(
    task_id: str = Query(..., description="TaskID returned by /recaptcha/in"),
) -> TaskResultResponse:
    """
    Return the current state of a solving task.
    Possible statuses: pending, processing, completed, failed.
    """
    record = await task_manager.get_task(task_id)

    if record is None:
        raise HTTPException(status_code=404, detail="Task not found.")

    status = record["status"]
    result = record.get("result") or {}

    return TaskResultResponse(
        task_id=task_id,
        status=status,
        score=result.get("score"),
        token=result.get("token"),
        proxy=result.get("proxy"),
        error=result.get("error"),
    )