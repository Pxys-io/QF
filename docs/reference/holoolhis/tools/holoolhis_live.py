import sys, time, json
from playwright.sync_api import sync_playwright

BASE = "https://boulaq.docuin.com"
OUT = "/home/pxy/HMS-rewrite/docs/reference/holoolhis"
phase = sys.argv[1]

with sync_playwright() as p:
    browser = p.chromium.connect_over_cdp("http://localhost:9222")
    ctx = browser.contexts[0]
    ctx.set_default_timeout(45000)
    pages = ctx.pages
    page = pages[0] if pages else ctx.new_page()
    page.set_viewport_size({"width":1440,"height":900})

    if phase == "fill":
        page.goto(BASE + "/login?ReturnUrl=%2Finpat%2Ftests", wait_until="networkidle", timeout=60000)
        time.sleep(0.8)
        page.fill("#hospital", "Boulaq")
        time.sleep(0.5)
        page.fill("#uname", "Operation")
        page.fill("#pass", "321321")
        page.check("#smartCaptchaCheck")
        time.sleep(1.5)
        page.query_selector("#smartCaptchaImage").screenshot(path=f"{OUT}/raw/captcha-live.png")
        st = page.evaluate("""()=>({sess:document.querySelector('#smartCaptchaSessionToken')?.value, chal:document.querySelector('#smartCaptchaChallengeToken')?.value})""")
        print(json.dumps(st))
        print("page ready; captcha saved")
    elif phase == "submit":
        ans = sys.argv[2]
        page.fill('input[name="SmartCaptchaAnswer"]', ans)
        time.sleep(0.3)
        body = page.evaluate("""()=>{const f=document.querySelector('form'); const fd=new FormData(f); const o={}; for(const [k,v] of fd.entries()){o[k]=String(v).slice(0,40)} return o;}""")
        print("POSTDATA:", json.dumps(body))
        with page.expect_navigation(timeout=45000) as nav:
            page.click('button[type="submit"]')
        try:
            page.wait_for_load_state("networkidle", timeout=30000)
        except Exception:
            pass
        time.sleep(2)
        print("URL:", page.url)
        print("TITLE:", page.title())
        print("BODY:", page.inner_text("body")[:800])
        page.screenshot(path=f"{OUT}/screens/02-dashboard.png", full_page=True)
        if "login" not in page.url.lower():
            ctx.storage_state(path="/tmp/holoolhis-state.json")
            print("STATE SAVED")
    browser.close()
