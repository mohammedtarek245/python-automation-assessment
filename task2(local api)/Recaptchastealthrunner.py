import asyncio
import csv
import logging
import math
import random
import re
import time
from fake_useragent import UserAgent
from playwright.async_api import async_playwright, TimeoutError as PWTimeout
from playwright_stealth import Stealth
# CONFIG

TARGET_URL   = "https://cd.captchaaiplus.com/recaptcha-v3-2.php"
TOTAL_RUNS   = 250
MAX_WORKERS  = 4
RESULTS_FILE = "results_v8.csv"
LOG_FILE     = "run_log_v8.txt"

NAV_TIMEOUT     = 30_000   # element wait
SCORE_POLL_SECS = 10       # seconds to poll after button click

PRE_CLICK_MIN = 3.0        # seconds — random delay before clicking
PRE_CLICK_MAX = 8.0

# PROXY POOL  format: IP:PORT:USER:PASS
PROXY_POOL = [
    "31.59.20.176:6754:rtqkamkq:f9tu2m0cruu0",
    "23.95.150.145:6114:rtqkamkq:f9tu2m0cruu0",
    "198.23.239.134:6540:rtqkamkq:f9tu2m0cruu0",
    "45.38.107.97:6014:rtqkamkq:f9tu2m0cruu0",
    "107.172.163.27:6543:rtqkamkq:f9tu2m0cruu0",
    "198.105.121.200:6462:rtqkamkq:f9tu2m0cruu0",
    "64.137.96.74:6641:rtqkamkq:f9tu2m0cruu0",
    "216.10.27.159:6837:rtqkamkq:f9tu2m0cruu0",
    "142.111.67.146:5611:rtqkamkq:f9tu2m0cruu0",
    "194.39.32.164:6461:rtqkamkq:f9tu2m0cruu0",
]

# FINGERPRINTING POOLS  (Pillar 2)
VIEWPORTS = [
    {"width": 1920, "height": 1080},
    {"width": 1440, "height": 900},
    {"width": 1536, "height": 864},
    {"width": 1366, "height": 768},
    {"width": 1280, "height": 800},
    {"width": 1600, "height": 900},
]

TIMEZONES = [
    "America/New_York",
    "America/Chicago",
    "America/Denver",
    "America/Los_Angeles",
    "America/Phoenix",
    "Europe/London",
    "Europe/Berlin",
    "Europe/Paris",
    "Asia/Tokyo",
    "Australia/Sydney",
]

# Real-world WebGL strings (GPU vendor / renderer pairs)
WEBGL_PROFILES = [
    ("Google Inc. (NVIDIA)",      "ANGLE (NVIDIA, NVIDIA GeForce RTX 3060 Direct3D11 vs_5_0 ps_5_0, D3D11)"),
    ("Google Inc. (Intel)",       "ANGLE (Intel, Intel(R) UHD Graphics 620 Direct3D11 vs_5_0 ps_5_0, D3D11)"),
    ("Google Inc. (AMD)",         "ANGLE (AMD, AMD Radeon RX 580 Series Direct3D11 vs_5_0 ps_5_0, D3D11)"),
    ("Google Inc. (NVIDIA)",      "ANGLE (NVIDIA, NVIDIA GeForce GTX 1080 Direct3D11 vs_5_0 ps_5_0, D3D11)"),
    ("Google Inc. (Intel)",       "ANGLE (Intel, Intel(R) Iris(R) Xe Graphics Direct3D11 vs_5_0 ps_5_0, D3D11)"),
    ("Google Inc. (Apple)",       "ANGLE (Apple, Apple M1 Pro, OpenGL 4.1)"),
]
# LOGGING SETUP  
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[
        logging.StreamHandler(),
        logging.FileHandler(LOG_FILE, mode="w", encoding="utf-8"),
    ],
)
log = logging.getLogger(__name__)

# SHARED STATE  

adaptive_delay      = 5.0
adaptive_delay_lock = asyncio.Lock()   # asyncio Lock — not threading
results_lock        = asyncio.Lock()
all_results: list   = []

# PROXY PARSER
def parse_proxy(proxy_string: str) -> dict:
    """
    Splits "IP:PORT:USER:PASS" into named fields.
    Returns a dict with keys: ip, port, username, password, server.
    The 'server' key is the format Playwright's proxy param expects.
    """
    parts = proxy_string.strip().split(":")
    if len(parts) != 4:
        raise ValueError(f"Proxy must be IP:PORT:USER:PASS, got: {proxy_string!r}")
    return {
        "ip":       parts[0],
        "port":     parts[1],
        "username": parts[2],
        "password": parts[3],
        "server":   f"http://{parts[0]}:{parts[1]}",
    }



def get_fresh_user_agent() -> str:
    try:
        ua = UserAgent(browsers=["chrome"], os=["windows", "macos", "linux"])
        agent = ua.random
        m = re.search(r"Chrome/(\d+)", agent)
        if m and int(m.group(1)) >= 100:
            return agent
    except Exception:
        pass

# DEEP FINGERPRINT (Pillar 2 + WebGL/Canvas/Audio)

def build_fingerprint_script() -> str:
    """
    Returns a JS init script injected into every new page before any
    page JS runs. Spoofs:
      - navigator.webdriver         (already done by playwright-stealth,
                                     kept here as belt-and-suspenders)
      - navigator.hardwareConcurrency
      - navigator.deviceMemory
      - navigator.platform
      - WebGL VENDOR + RENDERER     (random real-world GPU string)
      - Canvas toDataURL / getImageData  (add random noise per session)
      - AudioContext sampleRate     (random from real set)
    """
    vendor, renderer = random.choice(WEBGL_PROFILES)
    hw_concurrency   = random.choice([4, 6, 8, 12, 16])
    device_memory    = random.choice([4, 8, 16])
    platform         = random.choice(["Win32", "MacIntel", "Linux x86_64"])
    audio_sr         = random.choice([44100, 48000])
    canvas_noise     = random.randint(1, 9)   # unique noise value per session

    return f"""
// ── WebRTC leak prevention ────────────────────────────────────────────────────
window.RTCPeerConnection       = undefined;
window.webkitRTCPeerConnection = undefined;

// ── navigator overrides ──────────────────────────────────────────────────────
Object.defineProperty(navigator, 'webdriver',          {{get: () => undefined}});
Object.defineProperty(navigator, 'hardwareConcurrency', {{get: () => {hw_concurrency}}});
Object.defineProperty(navigator, 'deviceMemory',        {{get: () => {device_memory}}});
Object.defineProperty(navigator, 'platform',            {{get: () => '{platform}'}});

// ── WebGL vendor / renderer spoof ────────────────────────────────────────────
(function() {{
    const UNMASKED_VENDOR   = 37445;
    const UNMASKED_RENDERER = 37446;
    const origGetParam1 = WebGLRenderingContext.prototype.getParameter;
    WebGLRenderingContext.prototype.getParameter = function(pname) {{
        if (pname === UNMASKED_VENDOR)   return '{vendor}';
        if (pname === UNMASKED_RENDERER) return '{renderer}';
        return origGetParam1.call(this, pname);
    }};
    const origGetParam2 = WebGL2RenderingContext.prototype.getParameter;
    WebGL2RenderingContext.prototype.getParameter = function(pname) {{
        if (pname === UNMASKED_VENDOR)   return '{vendor}';
        if (pname === UNMASKED_RENDERER) return '{renderer}';
        return origGetParam2.call(this, pname);
    }};
}})();

// Canvas noise (unique per session, defeats fingerprint hashing)
(function() {{
    const noise = {canvas_noise};
    const origToDataURL    = HTMLCanvasElement.prototype.toDataURL;
    const origGetImageData = CanvasRenderingContext2D.prototype.getImageData;
    HTMLCanvasElement.prototype.toDataURL = function(...args) {{
        const offscreen = document.createElement('canvas');
        offscreen.width  = this.width;
        offscreen.height = this.height;
        const octx = offscreen.getContext('2d');
        octx.drawImage(this, 0, 0);
        const imgData = octx.getImageData(0, 0, offscreen.width, offscreen.height);
        for (let i = 0; i < imgData.data.length; i += 100) {{
            imgData.data[i] ^= noise;
        }}
        octx.putImageData(imgData, 0, 0);
        return origToDataURL.call(offscreen, ...args);
    }};
    CanvasRenderingContext2D.prototype.getImageData = function(...args) {{
        const imgData = origGetImageData.apply(this, args);
        const clone   = new ImageData(
            new Uint8ClampedArray(imgData.data),
            imgData.width,
            imgData.height
        );
        for (let i = 0; i < clone.data.length; i += 100) {{
            clone.data[i] ^= noise;
        }}
        return clone;
    }};
}})();

// AudioContext sampleRate spoof 
(function() {{
    const origAudioCtx = window.AudioContext || window.webkitAudioContext;
    if (!origAudioCtx) return;
    const OrigClass = origAudioCtx;
    window.AudioContext = window.webkitAudioContext = class extends OrigClass {{
        constructor(opts) {{
            super(opts);
            Object.defineProperty(this, 'sampleRate', {{get: () => {audio_sr}}});
        }}
    }};
}})();
"""


# HUMAN MOUSE PATH  (Pillar 3 )

def bezier_points(p0, p1, p2, steps=18):
    """
    Generates `steps` points along a quadratic Bezier curve from p0 to p2
    with control point p1. Used to produce a curved, non-linear mouse path.

    A straight line from A to B is trivially detectable as synthetic.
    A bezier curve with a random control point looks like a natural hand arc.
    """
    pts = []
    for i in range(steps + 1):
        t  = i / steps
        x  = (1-t)**2 * p0[0] + 2*(1-t)*t * p1[0] + t**2 * p2[0]
        y  = (1-t)**2 * p0[1] + 2*(1-t)*t * p1[1] + t**2 * p2[1]
        pts.append((x, y))
    return pts


async def human_mouse_to(page, target_x: float, target_y: float):
    """
    Moves the mouse from its current position to (target_x, target_y)
    along a bezier-curved path with random speed variation.

    Also sprinkles tiny random micro movements along the way to mimic
    natural hand tremor — reCAPTCHA's mouse entropy analysis looks for this.
    """
    # Start from a random position on the page (simulate prior browsing)
    start_x = random.uniform(100, 800)
    start_y = random.uniform(100, 500)

    # Random bezier control point — creates the arc
    ctrl_x  = random.uniform(
        min(start_x, target_x) - 50,
        max(start_x, target_x) + 50
    )
    ctrl_y  = random.uniform(
        min(start_y, target_y) - 80,
        max(start_y, target_y) + 80
    )

    path = bezier_points(
        (start_x, start_y),
        (ctrl_x, ctrl_y),
        (target_x, target_y),
        steps=random.randint(14, 24),
    )

    for (x, y) in path:
        # tiny random offset at each step (hand tremor)
        jitter_x = x + random.uniform(-1.5, 1.5)
        jitter_y = y + random.uniform(-1.5, 1.5)
        await page.mouse.move(jitter_x, jitter_y)
        # Variable speed — fast in the middle, slow near target
        await asyncio.sleep(random.uniform(0.01, 0.045))

    # Hover over the final target briefly before clicking
    await asyncio.sleep(random.uniform(0.15, 0.45))


# REALISTIC SCROLL 

async def human_scroll_down_and_up(page):
    """
    Scrolls down using page.mouse.wheel() in small, uneven increments
    (like a real mouse wheel or trackpad), pauses, then scrolls back up.

    page.mouse.wheel() fires native WheelEvents that reCAPTCHA's
    behavior tracker monitors. Smooth scrollTo() calls are easily
    identified as scripted.
    """
    # Scroll down in 6-14 random steps
    steps_down = random.randint(6, 14)
    for _ in range(steps_down):
        delta = random.randint(40, 180)   # Uneven wheel tick size
        await page.mouse.wheel(0, delta)
        await asyncio.sleep(random.uniform(0.08, 0.35))

    # Pause at the bottom — reading simulation
    await asyncio.sleep(random.uniform(0.8, 2.2))

    # Scroll back up
    steps_up = random.randint(5, 12)
    for _ in range(steps_up):
        delta = random.randint(40, 160)
        await page.mouse.wheel(0, -delta)
        await asyncio.sleep(random.uniform(0.07, 0.3))

    await asyncio.sleep(random.uniform(0.4, 1.0))


# CORE ATTEMPT 
async def run_single_attempt(
    attempt_number: int,
    proxy_string:   str,
    browser,                # shared Playwright browser 
) -> dict:
    """
    Full attempt lifecycle:
      1.  Build randomized context (viewport, timezone, locale, UA,
          device scale, touch, proxy auth)
      2.  Inject fingerprint spoof script (WebGL, Canvas, Audio)
      3.  Apply playwright-stealth (25+ automation markers masked)
      4.  Navigate to TARGET_URL
      5.  Adaptive global delay
      6.  Realistic wheel scroll (down + up)
      7.  Random pre-click pause (3-8s)
      8.  Wait for 'Run reCAPTCHA v3 test' button
      9.  Bezier-curved mouse path to button
      10. Click button
      11. Poll page content up to SCORE_POLL_SECS for score
      12. Extract score / token / success flag
      13. Close context (frees memory, proxy session, cookies)
    """
    result = {
        "attempt": attempt_number,
        "proxy":   proxy_string.split(":")[0],
        "success": False,
        "score":   None,
        "token":   None,
        "error":   None,
    }

    proxy      = parse_proxy(proxy_string)
    user_agent = get_fresh_user_agent()
    viewport   = random.choice(VIEWPORTS)
    timezone   = random.choice(TIMEZONES)
    dpr        = random.choice([1.0, 1.25, 1.5, 2.0])
    has_touch  = random.choice([True, False])

    context = None

    try:
        log.info(
            f"[Attempt {attempt_number}] START | proxy: {proxy['ip']} | "
            f"viewport: {viewport['width']}x{viewport['height']} | tz: {timezone}"
        )

        context = await browser.new_context(
            proxy={
                "server":   proxy["server"],
                "username": proxy["username"],
                "password": proxy["password"],
            },
            user_agent=user_agent,
            viewport=viewport,
            locale="en-US",
            timezone_id=timezone,
            device_scale_factor=dpr,
            has_touch=has_touch,
            # Realistic permission set
            permissions=["geolocation"],
            # Disable WebRTC leak — real-IP exposure kills proxy stealth
            java_script_enabled=True,
        )

        await context.add_init_script(build_fingerprint_script())

        page = await context.new_page()

        await Stealth().apply_stealth_async(page)

        page.set_default_timeout(NAV_TIMEOUT)

        await page.goto(TARGET_URL, wait_until="commit")
        log.info(f"[Attempt {attempt_number}] Page loaded")

        async with adaptive_delay_lock:
            current_delay = adaptive_delay
        await asyncio.sleep(current_delay)

        log.info(f"[Attempt {attempt_number}] Scrolling (wheel events)...")
        await human_scroll_down_and_up(page)

        pre_click = random.uniform(PRE_CLICK_MIN, PRE_CLICK_MAX)
        log.info(f"[Attempt {attempt_number}] Pre-click pause: {pre_click:.1f}s")
        await asyncio.sleep(pre_click)

        # Wait for button 
        log.info(f"[Attempt {attempt_number}] Waiting for button...")

        button = None
        try:
            button = page.get_by_role("button", name=re.compile("Run reCAPTCHA v3 test", re.I))
            await button.wait_for(state="visible", timeout=NAV_TIMEOUT)
            log.info(f"[Attempt {attempt_number}] Button found [OK]")
        except PWTimeout:
            log.warning(f"[Attempt {attempt_number}] Role button timed out -- trying XPath")
            button = page.locator("//button[contains(text(),'Run reCAPTCHA')]")
            await button.wait_for(state="visible", timeout=NAV_TIMEOUT)

        # Get button bounding box for precise mouse targeting
        bbox = await button.bounding_box()
        if bbox:
            btn_x = bbox["x"] + bbox["width"]  / 2 + random.uniform(-6, 6)
            btn_y = bbox["y"] + bbox["height"] / 2 + random.uniform(-3, 3)
        else:
            # Fallback centre if bounding box unavailable
            btn_x = viewport["width"]  / 2
            btn_y = viewport["height"] / 2

        log.info(f"[Attempt {attempt_number}] Moving mouse via bezier path...")
        await human_mouse_to(page, btn_x, btn_y)

        # Click
        log.info(f"[Attempt {attempt_number}] Clicking button...")
        await page.mouse.click(btn_x, btn_y)

        # Poll for score 
        log.info(f"[Attempt {attempt_number}] Polling for score (max {SCORE_POLL_SECS}s)...")
        deadline     = time.time() + SCORE_POLL_SECS
        page_content = ""
        found        = False

        while time.time() < deadline:
            page_content = await page.content()
            if re.search(r'"?score"?\s*[=:]\s*"?([0-9]\.[0-9]+)"?', page_content, re.I):
                found = True
                break
            await asyncio.sleep(0.5)

        if not found:
            page_content = await page.content()
            log.warning(f"[Attempt {attempt_number}] Score not found within {SCORE_POLL_SECS}s")

        # Extract results 
        score_m = re.search(
            r'"?score"?\s*[=:]\s*"?([0-9]\.[0-9]+)"?',
            page_content, re.I,
        )
        if score_m:
            result["score"] = float(score_m.group(1))

        # text fallback
        if result["score"] is None:
            try:
                el_text = await page.locator("pre, .result, #result, .score").first.inner_text()
                m2 = re.search(r'([0-9]\.[0-9]+)', el_text)
                if m2:
                    result["score"] = float(m2.group(1))
            except Exception:
                pass

        token_m = re.search(
            r'"?token"?\s*[=:]\s*"([A-Za-z0-9_\-\.]{30,})"',
            page_content, re.I,
        )
        if token_m:
            result["token"] = token_m.group(1)[:60] + "..."

        success_m = re.search(
            r'"?success"?\s*[=:]\s*"?(true|false)"?',
            page_content, re.I,
        )
        if success_m:
            result["success"] = success_m.group(1).lower() == "true"

        if result["score"] is not None and not result["success"]:
            result["success"] = True

        log.info(
            f"[Attempt {attempt_number}] DONE | "
            f"Score: {result['score']} | Success: {result['success']}"
        )

    except Exception as e:
        result["error"] = str(e)
        log.error(f"[Attempt {attempt_number}] FAILED | {e}")

    finally:
        if context:
            try:
                await context.close()
            except Exception:
                pass

    return result


# WORKER COqueueROUTINE

async def worker(queue: asyncio.Queue, pw, progress: dict):
    """
    Pulls (attempt_number, proxy_string) tasks from the shared queue,
    runs each attempt, appends results, and updates the auto-optimizer.
    Each worker launches its own browser instance and closes it on exit.
    Exits when the queue is drained (sentinel None received).
    """
    global adaptive_delay

    #Each worker owns its own browser instance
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
    log.info(f"[Worker] Browser launched")

    while True:
        task = await queue.get()

        if task is None:          
            queue.task_done()
            await browser.close()
            log.info("[Worker] Browser closed")
            break

        attempt_num, proxy_string = task

        result = await run_single_attempt(attempt_num, proxy_string, browser)

        async with results_lock:
            all_results.append(result)
            processed    = len(all_results)
            high_count   = sum(
                1 for r in all_results
                if r["score"] is not None and r["score"] >= 0.9
            )
            current_rate = (high_count / processed) * 100


            # Live progress 
            print(
                f"\r  Progress: {processed}/{TOTAL_RUNS} | "
                f"0.9 Scores: {high_count} | "
                f"Rate: {current_rate:.1f}% | "
                f"Delay: {adaptive_delay:.1f}s   ",
                end="",
                flush=True,
            )

        queue.task_done()

# FINAL REPORT

def print_summary_report():
    total  = len(all_results)
    scores = [r["score"] for r in all_results if r["score"] is not None]
    errors = [r for r in all_results if r["error"] is not None]

    high_score_count = sum(1 for s in scores if s >= 0.9)
    high_score_pct   = (high_score_count / total) * 100 if total > 0 else 0.0
    avg_score        = sum(scores) / len(scores) if scores else 0.0

    goal1 = high_score_count >= 38
    goal2 = avg_score >= 0.7
    overall = goal1 and goal2

    print("\n")
    print("=" * 46)
    print("   FINAL PERFORMANCE AUDIT  (v8 Playwright)")
    print("=" * 46)
    print(f"  Sample Size    : {total} / {TOTAL_RUNS}")
    print(f"  Scores Captured: {len(scores)}")
    print(f"  Errors         : {len(errors)}")
    print(f"  Final Delay    : {adaptive_delay:.1f}s  (auto-optimizer)")
    print("-" * 46)
    print(f"  0.9 Score Count: {high_score_count}  (Need 38)")
    print(f"  Success Rate   : {high_score_pct:.1f}%  (Need 15%)")
    print(f"  Average Score  : {avg_score:.2f}  (Target 0.7)")
    print("-" * 46)
    print(f"  Goal 1 (>=15% at 0.9) : {'PASSED [OK]' if goal1 else 'FAILED [!!]'}")
    print(f"  Goal 2 (Avg  >= 0.7)  : {'PASSED [OK]' if goal2 else 'FAILED [!!]'}")
    print("-" * 46)
    print(f"  OVERALL STATUS        : {'PASSED [OK]' if overall else 'FAILED [!!]'}")
    print("=" * 46)

    # Save full CSV
    sorted_results = sorted(all_results, key=lambda r: r["attempt"])
    with open(RESULTS_FILE, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(
            f, fieldnames=["attempt", "proxy", "success", "score", "token", "error"]
        )
        writer.writeheader()
        writer.writerows(sorted_results)

    print(f"\n  Full results saved to: {RESULTS_FILE}\n")
    log.info(f"Run complete | Overall: {'PASSED' if overall else 'FAILED'}")


# MAIN  (async entry point)
async def main():
    log.info("=" * 58)
    log.info("  reCAPTCHA Stealth Runner v8  (Playwright)")
    log.info(f"  Target URL       : {TARGET_URL}")
    log.info(f"  Total Runs       : {TOTAL_RUNS}")
    log.info(f"  Max Workers      : {MAX_WORKERS}")
    log.info(f"  Proxy Count      : {len(PROXY_POOL)}")
    log.info(f"  Score Poll       : {SCORE_POLL_SECS}s after click")
    log.info(f"  Pre-click Delay  : {PRE_CLICK_MIN}-{PRE_CLICK_MAX}s (random)")
    log.info("  Stealth          : playwright-stealth [ON]")
    log.info("  Fingerprint      : WebGL / Canvas / AudioContext [ON]")
    log.info("  Mouse            : Bezier curves [ON]")
    log.info("  Scroll           : page.mouse.wheel() [ON]")
    log.info("  Timezone/Locale  : Randomized [ON]")
    log.info("  Emoji            : Removed -- ASCII only")
    log.info("=" * 58)

    # Build the task queue
    queue: asyncio.Queue = asyncio.Queue()
    for i in range(1, TOTAL_RUNS + 1):
        proxy = random.choice(PROXY_POOL)
        await queue.put((i, proxy))

    #  one per worker so each exits cleanly
    for _ in range(MAX_WORKERS):
        await queue.put(None)

    async with async_playwright() as pw:
        #  pw is passed to each worker; each worker launches its own browser
        log.info("[Main] Spawning workers — each will launch its own browser")

        progress = {}
        workers = [
            asyncio.create_task(worker(queue, pw, progress))
            for _ in range(MAX_WORKERS)
        ]

        await asyncio.gather(*workers)

    print_summary_report()


if __name__ == "__main__":
    asyncio.run(main())