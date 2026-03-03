"""
solver_wrapper.py
Bridges the Task 2 API layer to the Task 1 Playwright solver.
Task 1 file: RecaptchaStealthRunner.py
"""

import asyncio
import logging
import random
import threading

import task_manager

from Recaptchastealthrunner import (
    run_single_attempt,
    PROXY_POOL,
)

logger = logging.getLogger("solver_wrapper")


def _run_in_new_loop(coro):
    """
    Runs an async coroutine in anew event loop inside a fresh thread.
    This bypasses the Windows ProactorEventLoop subprocess restriction that
    prevents Playwright from launching Chromium inside uvicorn's event loop.
    Returns the result or raises the exception from the coroutine.
    """
    result_holder = {}

    def thread_target():
        # Each thread gets a clean ProactorEventLoop — no conflict with uvicorn
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        try:
            result_holder["result"] = loop.run_until_complete(coro)
        except Exception as exc:
            result_holder["error"] = exc
        finally:
            loop.close()

    t = threading.Thread(target=thread_target, daemon=True)
    t.start()
    t.join()  # Block until Playwright finishes (this runs in executor, not main loop)

    if "error" in result_holder:
        raise result_holder["error"]
    return result_holder.get("result")


async def _solve(proxy_string: str, attempt_number: int) -> dict:
    """
    The actual Playwright coroutine — runs inside the dedicated thread's loop.
    """
    from playwright.async_api import async_playwright

    async with async_playwright() as pw:
        browser = await pw.chromium.launch(
            headless=False,
            args=[
                "--disable-blink-features=AutomationControlled",
                "--no-sandbox",
                "--disable-dev-shm-usage",
                "--disable-infobars",
                "--disable-features=WebRtcHideLocalIpsWithMdns",
                "--force-webrtc-ip-handling-policy=disable_non_proxied_udp",
            ],
        )
        try:
            raw = await run_single_attempt(
                attempt_number=attempt_number,
                proxy_string=proxy_string,
                browser=browser,
            )
        finally:
            await browser.close()

    return raw


async def execute_task(task_id: str, config: dict) -> None:
    """
    Entry point called by main.py for each incoming request.
    Offloads the Playwright work to a thread so uvicorn's event loop
    is never blocked and the Windows subprocess restriction is avoided.
    """
    await task_manager.update_task(task_id, "processing")

    proxy_string: str = config.get("proxy") or random.choice(PROXY_POOL)
    attempt_number: int = abs(hash(task_id)) % 100_000

    try:
        # Run Playwright in a separate thread with its own event loop
        loop = asyncio.get_event_loop()
        raw: dict = await loop.run_in_executor(
            None,  # default ThreadPoolExecutor
            _run_in_new_loop,
            _solve(proxy_string, attempt_number),
        )

        if raw.get("error"):
            result = {
                "status": "failed",
                "score":  raw.get("score"),
                "token":  raw.get("token"),
                "proxy":  raw.get("proxy"),
                "error":  raw["error"],
            }
            await task_manager.update_task(task_id, "failed", result)
            logger.error("Task %s failed | error=%s", task_id, raw["error"])
        else:
            result = {
                "status": "completed",
                "score":  raw.get("score"),
                "token":  raw.get("token"),
                "proxy":  raw.get("proxy"),
                "error":  None,
            }
            await task_manager.update_task(task_id, "completed", result)
            logger.info(
                "Task %s completed | score=%s proxy=%s",
                task_id, raw.get("score"), raw.get("proxy"),
            )

    except Exception as exc:
        logger.error("Task %s raised an unhandled exception: %s", task_id, exc)
        await task_manager.update_task(
            task_id,
            "failed",
            {
                "status": "failed",
                "score":  None,
                "token":  None,
                "proxy":  proxy_string.split(":")[0],
                "error":  str(exc),
            },
        )