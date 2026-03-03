"""
client_simulation.py
Full-cycle script simulating a customer using the Recaptcha Solver API.
Polls until a result is received or a timeout is reached.
"""

import time
import sys
import logging
import requests

# Configuration
API_BASE = "http://127.0.0.1:8000"
POLL_INTERVAL_SEC = 3
POLL_TIMEOUT_SEC = 120

TASK_PAYLOAD = {
    "site_url": "https://recaptcha-demo.appspot.com/recaptcha-v3-request-scores.php",
    "site_key": "6LdyC2cUAAAAACGuDKpXeDorzUDWXmdqeg-xy696",
    "action": "homepage",
}

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
)
logger = logging.getLogger("client_sim")


def submit_task() -> str:
    """POST /recaptcha/in — returns task_id."""
    url = f"{API_BASE}/recaptcha/in"
    response = requests.post(url, json=TASK_PAYLOAD, timeout=15)
    response.raise_for_status()
    data = response.json()
    logger.info("Task submitted. task_id=%s status=%s", data["task_id"], data["status"])
    return data["task_id"]


def poll_result(task_id: str) -> dict:
    """GET /recaptcha/res — polls until terminal status or timeout."""
    url = f"{API_BASE}/recaptcha/res"
    deadline = time.time() + POLL_TIMEOUT_SEC

    while time.time() < deadline:
        response = requests.get(url, params={"task_id": task_id}, timeout=15)

        if response.status_code == 404:
            logger.error("Task %s not found.", task_id)
            sys.exit(1)

        response.raise_for_status()
        data = response.json()
        status = data["status"]
        logger.info("Poll — task_id=%s status=%s", task_id, status)

        if status == "completed":
            return data
        if status == "failed":
            logger.error("Solver failed. Details: %s", data.get("error"))
            sys.exit(1)

        time.sleep(POLL_INTERVAL_SEC)

    logger.error("Timed out waiting for task %s after %ds.", task_id, POLL_TIMEOUT_SEC)
    sys.exit(1)


def main():
    logger.info("=== Recaptcha Solver API — Client Simulation ===")

    task_id = submit_task()
    result = poll_result(task_id)

    token_preview = (result["token"] or "")[:60] + "..."
    logger.info("SUCCESS")
    logger.info("  task_id : %s", result["task_id"])
    logger.info("  status  : %s", result["status"])
    logger.info("  score   : %s", result["score"])
    logger.info("  proxy   : %s", result["proxy"])
    logger.info("  token   : %s", token_preview)


if __name__ == "__main__":
    main()