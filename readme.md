# reCAPTCHA Stealth Automation Suite

An automation system for reCAPTCHA v3 solving, built across four progressive tasks: a stealth Playwright solver, a FastAPI service layer, a CAPTCHA image scraper, and a distributed architecture on AWS.


## Table of Contents

- [Task 1 — Stealth reCAPTCHA Solver](#task-1--stealth-recaptcha-solver)
- [Task 2 — Python API Framework](#task-2--python-api-framework)
- [Task 3 — CAPTCHA Image Scraper](#task-3--captcha-image-scraper)
- [Task 4 — Distributed AWS Architecture](#task-4--distributed-aws-architecture)
- [Architecture Diagrams](#architecture-diagrams)



## Task 1 — Stealth reCAPTCHA Solver

### Overview

The solver is a Playwright-based automation script engineered around four stealth pillars to achieve a high reCAPTCHA v3 human score. The standard Selenium approach was evaluated and rejected early , Playwright was adopted specifically because it provides deeper browser control and avoids common bot-detection signals.

### The Four Pillars of Stealth

#### Pillar 1 — IP & Identity Isolation (60% Weight)

The single most impactful factor. Webshare Free Datacenter IPs are hard-blacklisted by Google at the TCP level, capping every run at a `0.1` score regardless of any other stealth measure applied.

| Phase | Proxy Type | Expected Score | Purpose |
|-------|-----------|---------------|---------|
| Phase A — Stress Test | Webshare Datacenter (Free) | 0.1 | Validates 250-run stability without RAM leaks or zombie processes |
| Phase B — Production | Webshare Residential (1GB) | 0.7 – 0.9 | Bypasses IP reputation checks with real residential IPs |

**Why Residential Proxies:** Residential IPs are registered to real homes. Google cannot block them without blocking real users, which unlocks the high-trust score range. The script already parses `IP:Port:User:Pass` format — switching is a credential swap in `.env` or the proxy list.

#### Pillar 2 — Deep Fingerprint Spoofing (20% Weight)

- **Randomized Viewports:** Each run selects from common resolutions (`1920x1080`, `1536x864`, etc.) to avoid default bot-sized windows.
- **Hardware Masks:** Injected JavaScript spoofs WebGL GPU strings, Canvas noise, and AudioContext fingerprints so no two runs appear to originate from the same machine.

#### Pillar 3 — Behavioral Analysis (10% Weight)

- **Bézier Waypoints:** Mouse movement passes through 3–5 random intermediate coordinates using curved arcs rather than straight mathematical lines.
- **Micro Jitters:** Added `0.1s–0.3s` pauses to simulate human muscle inaccuracy.

#### Pillar 4 — Session Warm-up & Memory (10% Weight)

- A strict `finally` block enforces `context.close()` after every run to ensure the 250-run stress test does not leak RAM or leave zombie processes.
- A `google.com` pre-warm visit is performed before the target page to give the session minimal Google trust credit.

### Performance Audit Findings

A 250-run stress test confirmed architectural stability — the script completed all runs and intelligently scaled delays up to `30.0s` to attempt trust recovery. The `0.1` flatline across all captured scores is a statistical confirmation of a hard IP blacklist, not a code failure.

| Success Status | Score | Classification | Root Cause |
|---------------|-------|---------------|-----------|
| TRUE | 0.1 | Script bypassed detection | Google rejects the Datacenter IP range at network level |
| FALSE | (Empty) | Proxy Death | Proxy failed to connect or Google reset the connection before page load |

162 errors (64% failure rate) represent connection resets and timeouts — Google refusing at the TCP level or the proxy provider buckling under load.

### Score Breakdown by Factor

| Factor | Weight | Notes |
|--------|--------|-------|
| IP Reputation | ~40% | Datacenter = 0.1 floor. Residential = 0.5–0.7 baseline. Clean residential with history = 0.7–0.9 |
| Browser Fingerprint | ~25% | `webdriver` flag, missing `window.chrome`, SwiftShader GPU, canvas/WebGL consistency, timezone vs IP mismatch |
| Behaviour | ~20% | Time on page, mouse entropy, scroll events, click coordinates, keyboard events |
| Session / Cookies | ~15% | Google NID/HSID cookies provide trust credit. Fresh contexts start neutral |

### Enterprise Error Reference

| Error Code | Meaning | Fix |
|-----------|---------|-----|
| `AUTOMATION` | Full stealth detection | Enable all navigator overrides |
| `LOW_INTERACTION_RATE` | Not enough events before token generation | Add idle mouse movement during the wait period |
| `SUSPICIOUS_ENVIRONMENT` | SwiftShader GPU or missing fonts detected | Apply WebGL spoof and font launch args |
| Timezone mismatch | IP country ≠ browser timezone | Align timezone arg with proxy's country |

### Token Acquisition Methods

**Method 1 — Browser-Native:** Run reCAPTCHA inside a real Chromium instance. The live environment collects signals and `grecaptcha.execute()` returns a scored token directly.

**Method 2 — Third-Party Service:** Skip the browser entirely. Send the `sitekey` and `pageurl` to a service like 2captcha (~$1–3 per thousand tokens). Drop the returned token into `g-recaptcha-response`. The server cannot distinguish between the two since it only validates Google's cryptographic signature on the token.

> **Token Lifetime:** Tokens expire in 2 minutes. Keep the full solve attempt under 90 seconds. Always match the `action` string exactly to what the site's JavaScript expects — a mismatch causes server-side rejection regardless of score.

---

## Task 2 — Python API Framework

### Overview

Task 1 was a script — powerful but manual. Task 2 wraps it in a FastAPI service, turning the solver into a callable, parallelizable API that any application or teammate can use without access to the codebase or the machine.

### Endpoints

| Method | Endpoint | Description |
|--------|---------|-------------|
| `POST` | `/recaptcha/in` | Accepts a solve request, starts the solver in the background, returns a `task_id` immediately |
| `GET` | `/recaptcha/res?task_id=...` | Returns the current task status: `processing`, `completed`, or `failed` |

### File Structure

```
RecaptchaStealthRunner.py   ← Task 1 solver (unchanged)
main.py                     ← API server, endpoints, Pydantic request validation
task_manager.py             ← In-memory task state store
solver_wrapper.py           ← Bridge between the API and the Task 1 solver
client_simulation.py        ← Simulates a real customer polling the API
```

### Request Flow

**1. Client submits a solve request:**
```json
POST /recaptcha/in
{
  "site_url": "https://cd.captchaaiplus.com/recaptcha-v3-2.php",
  "site_key": "6LdyC2cUAAAAACGuDKpXeDorzUDWXmdqeg-xy696",
  "action": "homepage"
}
```

**2. API responds in milliseconds** (before the browser even launches):
```json
{
  "task_id": "b864aa49-...",
  "status": "processing"
}
```

**3. `solver_wrapper.py` runs the Task 1 solver in a background thread** and writes the result to the task store on completion.

**4. Client polls and receives the completed result:**
```json
{
  "task_id": "b864aa49-...",
  "status": "completed",
  "score": 0.9,
  "token": "03AGdBq24PBj8...",
  "proxy": "31.59.20.176"
}
```

The decoupled design means the HTTP connection is never held open for the full solve duration, and multiple solve jobs can run in parallel without blocking each other.

---

## Task 3 — CAPTCHA Image Scraper

### Overview

The BLS Spain appointment portal for Egypt uses an image-based CAPTCHA. This scraper programmatically extracts the exact images a real human sees on screen, along with the instruction text displayed alongside them — filtering out the much larger set of hidden or off-screen DOM elements.

### The Problem with Naive Scraping

A raw DOM scan of the page returns 54 `<img>` tags. A human sees 9. Sending all 54 to a downstream pipeline breaks any process that depends on matching the real user experience.

### Phase 1 — Naive Approach (Failed)

```python
imgs = driver.find_elements(By.TAG_NAME, "img")
visible = [img for img in imgs if img.is_displayed()]
```

Selenium's `.is_displayed()` only catches `display:none` and `visibility:hidden`. It passes elements with zero dimensions or off-screen coordinates. Still returned invisible images.

### Phase 2 — Real Visibility Detection (Worked)

Replaced with a three-layer check using JavaScript's `getBoundingClientRect()`:

```python
def is_visible(driver, element) -> bool:
    if not element.is_displayed():
        return False

    rect = driver.execute_script(
        "var r = arguments[0].getBoundingClientRect();"
        "return {top:r.top, left:r.left, bottom:r.bottom, right:r.right, width:r.width, height:r.height};",
        element,
    )

    if rect["width"] <= 0 or rect["height"] <= 0:
        return False

    vw = driver.execute_script("return window.innerWidth;")
    vh = driver.execute_script("return window.innerHeight;")

    if rect["right"] <= 0 or rect["bottom"] <= 0:
        return False
    if rect["left"] >= vw or rect["top"] >= vh:
        return False

    return True
```

### Phase 3 — Base64 Validation

Images are embedded as `data:` URIs, not HTTP URLs. A regex gate filters out placeholders, broken refs, and external URLs before anything enters the pipeline:

```python
BASE64_PATTERN = re.compile(r"^data:image/[a-zA-Z+]+;base64,.+")

def is_valid_base64(src: str) -> bool:
    return bool(src and BASE64_PATTERN.match(src))
```

### Phase 4 — Text Extraction

Scans common text-bearing tags with deduplication to prevent capturing the same content when a parent `<div>` and its child `<p>` both hold identical text:

```python
tags = ["h1", "h2", "h3", "h4", "p", "label", "span", "div", "strong", "li"]

for tag in tags:
    for el in driver.find_elements(By.TAG_NAME, tag):
        text = el.text.strip()
        if not text or text in seen or any(text in s for s in seen):
            continue
        if is_visible(driver, el):
            seen.add(text)
            results.append({"tag": tag, "text": text})
```

### Output Files

| File | Contents |
|------|---------|
| `allimages.json` | All 54 base64 images found anywhere in the DOM |
| `visible_images_only.json` | The 34 images a human can actually see |
| `visible_text.json` | The 4 instruction text entries visible on screen |

**Example `visible_text.json`:**
```json
{
  "total": 4,
  "entries": [
    { "tag": "p", "text": "Clear Selection" },
    { "tag": "p", "text": "Reload Images" },
    { "tag": "p", "text": "Submit Selection" }
  ]
}
```

---

## Task 4 — Distributed AWS Architecture

### Overview

Solving reCAPTCHAs takes up to 120 seconds. Holding an HTTP connection open that long is not viable. The entire system is built around one principle: **decouple the request from the work.**

### Request Lifecycle

1. **Client** sends a solve request to the ALB.
2. **ALB** terminates SSL, runs health checks, and routes to one of two stateless API Service instances on ECS Fargate.
3. **API Service** writes a `PENDING` record to RDS and publishes a message to Amazon MQ — then **immediately returns a `task_id`**. The client is free before any real work begins.
4. **Amazon MQ (RabbitMQ)** holds the work. Messages hit `recaptcha.exchange` (Direct, Durable) and route via binding key `task.recaptcha` to `recaptcha.tasks`, the durable work queue.
5. **Worker Pool** (ECS Fargate, autoscale 2–10) pulls one job at a time (`prefetch=1`), runs the solver (120s timeout), writes `COMPLETED` + token to RDS, and `basic.ack`s on success or `basic.nack`s on failure.
6. **Dead-Letter Queue (`recaptcha.dlq`)** catches jobs that exhaust all retries. Non-zero depth here indicates a systemic failure.
7. **Client polls** `GET /tasks/{id}` — RDS returns current status and token when ready.

### Why Amazon MQ over SQS

Amazon MQ was chosen specifically for: exchange routing, binding keys, and `prefetch=1` control. `prefetch=1` ensures each worker takes exactly one job at a time, preventing a slow solver from starving the queue. SQS does not offer equivalent per-consumer flow control.

### Messaging Roles

| Role | Component |
|------|----------|
| Producer | API Service — publishes jobs to `recaptcha.exchange` |
| Consumer | Worker Pool — pulls from `recaptcha.tasks`, acks or nacks |
| Broker | Amazon MQ (RabbitMQ) — `recaptcha.exchange` routes, `recaptcha.tasks` holds work in flight |
| Dead Letter | `recaptcha.dlq` — catches exhausted retries |

### AWS Services

| Service | Role |
|---------|------|
| **ALB** | Entry point, SSL termination, health routing |
| **ECS Fargate** | Stateless API (×2 replicas) + Worker Pool (autoscale 2–10) |
| **Amazon MQ** | Managed RabbitMQ broker |
| **RDS PostgreSQL** | Tasks table + audit log, Multi-AZ failover |
| **CloudWatch** | Metrics, logs, and dashboards for ALB, ECS, RDS, and Amazon MQ |
| **SNS + Chatbot** | Alerting to Slack, email, and PagerDuty |

### Worker Step Sequence

Each worker follows a strict four-step sequence per job:

1. **Idempotency check** — prevent double-processing
2. **Call external reCAPTCHA Solver** — 120s timeout
3. **Write `COMPLETED` + token to RDS**
4. **`basic.ack`** on success / **`basic.nack`** on failure

### Observability

All observability is handled through **CloudWatch** — metrics from ALB, ECS, RDS, and Amazon MQ, plus structured JSON logs from the API and Workers. CloudWatch Alarms route through **SNS + Chatbot** to Slack, email, or PagerDuty.

---

## Architecture Diagrams

### System Architecture Overview

![Architecture Diagram](arch.png)

### Architecture Detail — Part 2

![Architecture Detail Part 2](arch(part2)%20.png)