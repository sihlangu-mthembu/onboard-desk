"""Browser smoke test: open the portal, start a referred sample case, ask the assistant, fail on any page error.
Usage: python portal/tests/browser_smoke.py http://localhost:8000
"""
import sys

from playwright.sync_api import sync_playwright

base = sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8000"
errors = []
with sync_playwright() as p:
    b = p.chromium.launch()
    pg = b.new_page(viewport={"width": 1200, "height": 800})
    pg.on("pageerror", lambda e: errors.append(str(e)))
    pg.goto(base)
    pg.wait_for_selector(".samples button")
    pg.locator(".samples button", has_text="account holder mismatch").first.click()
    pg.wait_for_selector(".todo", timeout=15000)
    assert "account holder" in pg.locator(".todo").inner_text().lower()
    pg.fill("input[aria-label='Your question']", "Why is my application on hold?")
    pg.click("text=Send")
    pg.wait_for_function("document.querySelector('.msg.assistant')?.innerText.includes('Bedrock')", timeout=15000)
    pg.screenshot(path="portal-smoke.png")
    b.close()
if errors:
    sys.exit("page errors: " + " | ".join(errors))
print("portal smoke test passed: case referred with its reason, assistant reply streamed")
