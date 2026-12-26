import json, time
from playwright.sync_api import sync_playwright

BASE = "https://boulaq.docuin.com"
OUT = "/home/pxy/HMS-rewrite/docs/reference/holoolhis"
STATE = "/tmp/holoolhis-state.json"

answer = "GYZ8D"

with sync_playwright() as p:
    b = p.chromium.launch(executable_path="/usr/bin/chromium", headless=True,
                          args=["--no-sandbox"])
    ctx = b.new_context(viewport={"width":1440,"height":900}, locale="en-US")
    page = ctx.new_page()
    page.goto(BASE + "/login?ReturnUrl=%2Finpat%2Ftests", wait_until="networkidle", timeout=60000)
    time.sleep(0.6)
    page.fill("#hospital", "Boulaq")
    time.sleep(0.4)
    page.fill("#uname", "Operation")
    page.fill("#pass", "321321")
    page.check("#smartCaptchaCheck")
    time.sleep(1.2)
    page.query_selector("#smartCaptchaImage").screenshot(path=f"{OUT}/raw/captcha-used.png")
    page.fill('input[name="SmartCaptchaAnswer"]', answer)
    time.sleep(0.3)
    page.click('button[type="submit"]')
    try:
        page.wait_for_load_state("networkidle", timeout=30000)
    except Exception:
        pass
    time.sleep(2)
    print("URL:", page.url)
    print("TITLE:", page.title())
    body = page.inner_text("body")[:1500]
    print("BODY:", body)
    page.screenshot(path=f"{OUT}/screens/02-dashboard.png", full_page=True)
    if "login" not in page.url.lower():
        ctx.storage_state(path=STATE)
        print("STATE SAVED")
    b.close()
