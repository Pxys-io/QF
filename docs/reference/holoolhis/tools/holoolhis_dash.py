import json, time
from playwright.sync_api import sync_playwright

BASE = "https://boulaq.docuin.com"
OUT = "/home/pxy/HMS-rewrite/docs/reference/holoolhis"

with sync_playwright() as p:
    browser = p.chromium.connect_over_cdp("http://localhost:9222")
    ctx = browser.contexts[0]
    page = ctx.pages[0]
    print("URL", page.url)
    info = page.evaluate("""() => {
      const cards = [...document.querySelectorAll('a[href]')].map(a=>({
        text: a.innerText.trim().replace(/\\s+/g,' ').slice(0,80), href: a.getAttribute('href'), cls: a.className.slice(0,60)
      })).filter(x=>x.href && !x.href.startsWith('#'));
      return {
        title: document.title,
        navHTML: document.querySelector('nav')?.outerHTML.slice(0,3000),
        headerHTML: document.querySelector('header')?.outerHTML.slice(0,3000),
        cards,
        bodySections: [...document.querySelectorAll('h2,h3')].map(h=>h.innerText.trim())
      };
    }""")
    print(json.dumps(info, indent=1)[:12000])
    browser.close()
