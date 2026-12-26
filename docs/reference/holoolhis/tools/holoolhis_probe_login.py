import json, sys, time
from playwright.sync_api import sync_playwright

BASE = "https://boulaq.docuin.com"
OUT = "/home/pxy/HMS-rewrite/docs/reference/holoolhis"

def dump_page(page, label):
    info = page.evaluate("""() => {
      const out = {url: location.href, title: document.title};
      out.forms = [...document.querySelectorAll('form')].map(f => ({
        action: f.getAttribute('action'), method: f.getAttribute('method'),
        id: f.id, cls: f.className,
        fields: [...f.querySelectorAll('input,select,textarea')].map(e => ({
          tag: e.tagName.toLowerCase(), type: e.type||'', name: e.name||'', id: e.id||'',
          label: (() => { const l=document.querySelector('label[for="'+e.id+'"]'); return l?l.innerText.trim():''; })(),
          placeholder: e.placeholder||'', required: e.required, value: (e.type==='password'?'':e.value)||'',
          pattern: e.getAttribute('pattern')||'', min: e.getAttribute('min')||'', max: e.getAttribute('max')||''
        }))
      }));
      out.inputs = [...document.querySelectorAll('input,select,textarea')].map(e => ({
        tag:e.tagName.toLowerCase(), type:e.type||'', name:e.name||'', id:e.id||'',
        placeholder:e.placeholder||'', required:e.required, hidden:e.type==='hidden'
      }));
      out.buttons = [...document.querySelectorAll('button,input[type=submit],input[type=button],a.btn')].map(b=>({
        text:(b.innerText||b.value||'').trim(), type:b.type||'', tag:b.tagName.toLowerCase()
      }));
      out.links = [...document.querySelectorAll('a[href]')].map(a=>({text:a.innerText.trim().slice(0,80), href:a.href}));
      out.headings = [...document.querySelectorAll('h1,h2,h3,h4')].map(h=>h.innerText.trim()).filter(Boolean);
      out.images = [...document.querySelectorAll('img')].map(i=>({src:i.src, id:i.id, cls:i.className, w:i.naturalWidth, h:i.naturalHeight}));
      return out;
    }""")
    print(f"=== {label} ===")
    print(json.dumps(info, indent=1)[:8000])
    return info

with sync_playwright() as p:
    b = p.chromium.launch(executable_path="/usr/bin/chromium", headless=True,
                          args=["--no-sandbox"])
    ctx = b.new_context(viewport={"width":1440,"height":900}, locale="en-US")
    page = ctx.new_page()
    page.goto(BASE + "/login?ReturnUrl=%2Finpat%2Ftests", wait_until="networkidle", timeout=60000)
    time.sleep(2)
    dump_page(page, "LOGIN INITIAL")
    page.screenshot(path=f"{OUT}/screens/01-login.png", full_page=True)
    b.close()
