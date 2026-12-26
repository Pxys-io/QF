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
    time.sleep(1)
    page.fill("#hospital", "Boulaq")
    time.sleep(0.5)
    page.check("#smartCaptchaCheck")
    time.sleep(1.5)
    # inspect captcha area
    print(page.evaluate("""() => {
      const img=document.querySelector('#smartCaptchaImage');
      const box=img ? img.closest('div') : null;
      return {
        imgSrc: img?img.src:null, w: img?img.naturalWidth:0, h: img?img.naturalHeight:0,
        boxHTML: box?box.outerHTML.slice(0,1500):null,
        tokens: [...document.querySelectorAll('#smartCaptchaSessionToken,#smartCaptchaPassToken,#smartCaptchaChallengeToken')].map(e=>({id:e.id,name:e.name,value:e.value}))
      };
    }"""))
    page.screenshot(path=f"{OUT}/screens/01b-login-with-captcha.png", full_page=True)
    # screenshot captcha container
    try:
        el = page.query_selector("#smartCaptchaImage")
        if el:
            el.screenshot(path=f"{OUT}/raw/captcha.png")
            print("captcha screenshot saved")
    except Exception as e:
        print("captcha shot err", e)
    b.close()
