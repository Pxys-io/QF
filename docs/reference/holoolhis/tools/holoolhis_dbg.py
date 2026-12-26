import json, time
from playwright.sync_api import sync_playwright

BASE = "https://boulaq.docuin.com"
OUT = "/home/pxy/HMS-rewrite/docs/reference/holoolhis"

with sync_playwright() as p:
    b = p.chromium.launch(executable_path="/usr/bin/chromium", headless=True,
                          args=["--no-sandbox"])
    ctx = b.new_context(viewport={"width":1440,"height":900}, locale="en-US")
    page = ctx.new_page()
    page.goto(BASE + "/login?ReturnUrl=%2Finpat%2Ftests", wait_until="networkidle", timeout=60000)
    time.sleep(0.6)
    page.fill("#hospital", "Boulaq")
    time.sleep(0.5)
    # answer field state before checkbox
    print("before check:", page.evaluate("""()=>{const e=document.querySelector('input[name=SmartCaptchaAnswer]'); return e?{disabled:e.disabled,readonly:e.readOnly,vis:e.offsetParent!==null}:null}"""))
    page.check("#smartCaptchaCheck")
    time.sleep(1.5)
    print("after check:", page.evaluate("""()=>{const e=document.querySelector('input[name=SmartCaptchaAnswer]'); const c=document.querySelector('#smartCaptchaImage'); return {disabled:e.disabled,readonly:e.readOnly,vis:e.offsetParent!==null, imgSrc:c.src.slice(0,40), imgW:c.naturalWidth, sess:document.querySelector('#smartCaptchaSessionToken')?.value?.slice(0,12), chal:document.querySelector('#smartCaptchaChallengeToken')?.value?.slice(0,12)}}"""))
    page.query_selector("#smartCaptchaImage").screenshot(path=f"{OUT}/raw/captcha2.png")
    page.fill('input[name="SmartCaptchaAnswer"]', "TEST")
    print("filled:", page.input_value('input[name="SmartCaptchaAnswer"]'))
    print("all form data:", page.evaluate("""()=>{const f=document.querySelector('form'); const fd=new FormData(f); const o={}; for(const [k,v] of fd.entries()){o[k]=String(v).slice(0,30)} return o;}"""))
    page.screenshot(path=f"{OUT}/raw/before-submit.png", full_page=True)
    b.close()
