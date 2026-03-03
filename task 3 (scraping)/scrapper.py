"""
scraper.py

Extracts base64 captcha images and visible instruction text from  captcha page.

Outputs:
    allimages.json           - Every base64 image found in the DOM
    visible_images_only.json - Only images visible to a human (expected: 9)
    visible_text.json        - Visible instruction text on the page
"""

import json
import logging
import re
import time
from pathlib import Path

from selenium import webdriver
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.chrome.service import Service
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC
from webdriver_manager.chrome import ChromeDriverManager


# Config 

TARGET_URL = (
    "https://egypt.blsspainglobal.com/Global/CaptchaPublic/GenerateCaptcha"
    "?data=4CDiA9odF2%2b%2bsWCkAU8htqZkgDyUa5SR6waINtJfg1ThGb6rPIIpxNjefP9"
    "UkAaSp%2fGsNNuJJi5Zt1nbVACkDRusgqfb418%2bScFkcoa1F0I%3d"
)

ALL_IMAGES_FILE     = Path("allimages.json")
VISIBLE_IMAGES_FILE = Path("visible_images_only.json")
VISIBLE_TEXT_FILE   = Path("visible_text.json")

PAGE_LOAD_TIMEOUT = 20
BASE64_PATTERN = re.compile(r"^data:image/[a-zA-Z+]+;base64,.+")

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s", datefmt="%H:%M:%S")
log = logging.getLogger(__name__)

#  Browser

def build_driver() -> webdriver.Chrome:
    """Return a headless Chrome driver with a realistic user agent."""
    options = Options()
    options.add_argument("--headless=new")
    options.add_argument("--no-sandbox")
    options.add_argument("--disable-dev-shm-usage")
    options.add_argument("--window-size=1400,900")
    options.add_argument("--disable-gpu")
    options.add_argument(
        "user-agent=Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    )
    driver = webdriver.Chrome(service=Service(ChromeDriverManager().install()), options=options)
    driver.implicitly_wait(5)
    return driver


def load_page(driver: webdriver.Chrome) -> None:
    """Navigate to the target URL and wait for images to appear in the DOM."""
    log.info("Loading: %s", TARGET_URL)
    driver.get(TARGET_URL)
    try:
        WebDriverWait(driver, PAGE_LOAD_TIMEOUT).until(
            EC.presence_of_all_elements_located((By.TAG_NAME, "img"))
        )
        time.sleep(1.5)  # allow dynamic content to finish rendering
    except Exception as exc:
        log.warning("Page load timeout: %s", exc)


#  Helpers

def is_valid_base64(src: str) -> bool:
    """Return True if src is a non-empty base64 data URI."""
    return bool(src and BASE64_PATTERN.match(src))


def is_visible(driver: webdriver.Chrome, element) -> bool:
    """
    Return True if the element is visible to a human.

    Three checks must all pass:
      1. Selenium reports the element as displayed (not hidden via CSS)
      2. The element has a positive width and height
      3. The element overlaps the current viewport
    """
    try:
        if not element.is_displayed():
            return False

        # getBoundingClientRect gives position and size relative to the viewport
        rect = driver.execute_script(
            "var r = arguments[0].getBoundingClientRect();"
            "return {top:r.top, left:r.left, bottom:r.bottom, right:r.right, width:r.width, height:r.height};",
            element,
        )

        if rect["width"] <= 0 or rect["height"] <= 0:
            return False

        vw = driver.execute_script("return window.innerWidth;")
        vh = driver.execute_script("return window.innerHeight;")

        # Fail if the element is entirely outside the viewport on any side
        if rect["right"] <= 0 or rect["bottom"] <= 0:
            return False
        if rect["left"] >= vw or rect["top"] >= vh:
            return False

        return True

    except Exception:
        return False


#Extraction

def extract_all_base64_images(driver: webdriver.Chrome) -> list[dict]:
    """Return metadata + src for every base64 <img> in the DOM."""
    images = []
    for idx, img in enumerate(driver.find_elements(By.TAG_NAME, "img")):
        src = img.get_attribute("src") or ""
        if not is_valid_base64(src):
            continue
        images.append({
            "index": idx,
            "alt":   img.get_attribute("alt") or "",
            "class": img.get_attribute("class") or "",
            "src":   src,
        })
    log.info("Base64 images in DOM: %d", len(images))
    return images


def extract_visible_images(driver: webdriver.Chrome, all_images: list[dict]) -> list[dict]:
    """Filter all_images down to only those currently visible in the viewport."""
    # Map src -> element so we can run visibility checks without re-querying the DOM
    src_to_el = {
        img.get_attribute("src"): img
        for img in driver.find_elements(By.TAG_NAME, "img")
        if is_valid_base64(img.get_attribute("src") or "")
    }

    visible = [
        entry for entry in all_images
        if is_visible(driver, src_to_el[entry["src"]])
    ]

    log.info("Visible images: %d", len(visible))
    if len(visible) < 9:
        log.warning("Expected 9 visible images, got %d. Page may not have fully rendered.", len(visible))
    return visible


def extract_visible_text(driver: webdriver.Chrome) -> list[dict]:
    """Return unique visible text entries from common text-bearing tags."""
    tags = ["h1", "h2", "h3", "h4", "p", "label", "span", "div", "strong", "li"]
    seen = set()
    results = []

    for tag in tags:
        for el in driver.find_elements(By.TAG_NAME, tag):
            try:
                text = el.text.strip()
            except Exception:
                continue

            # Skip empty, already seen, or text that is a subset of something already captured
            if not text or text in seen or any(text in s for s in seen):
                continue

            if is_visible(driver, el):
                seen.add(text)
                results.append({"tag": tag, "text": text})

    log.info("Visible text entries: %d", len(results))
    return results


#  Output

def write_json(filepath: Path, data: object) -> None:
    """Write data to a UTF-8 JSON file."""
    with open(filepath, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    log.info("Saved: %s (%d bytes)", filepath, filepath.stat().st_size)


# Main 

def run() -> None:
    driver = build_driver()
    try:
        load_page(driver)

        all_images = extract_all_base64_images(driver)
        write_json(ALL_IMAGES_FILE, {"total": len(all_images), "images": all_images})

        visible_images = extract_visible_images(driver, all_images)
        write_json(VISIBLE_IMAGES_FILE, {"total": len(visible_images), "images": visible_images})

        visible_text = extract_visible_text(driver)
        write_json(VISIBLE_TEXT_FILE, {"total": len(visible_text), "entries": visible_text})

        log.info("Done.")
    except Exception as exc:
        log.error("Scrape failed: %s", exc, exc_info=True)
        raise
    finally:
        driver.quit()


if __name__ == "__main__":
    run()