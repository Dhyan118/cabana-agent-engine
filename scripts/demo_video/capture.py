"""Drive the running app with Playwright and save a JPEG of every demo moment (needs a fresh, seeded stack)."""

import asyncio
import os
import shutil
from pathlib import Path

from playwright.async_api import async_playwright

B = os.getenv("API_URL", "http://localhost:8000")
ROOT = Path(__file__).parent
OUT = ROOT / "shots"
OUT.mkdir(exist_ok=True)
shutil.copy(ROOT.parents[1] / "docs" / "architecture.png", OUT / "arch.png")
EMAIL, PW = os.environ["ADMIN_EMAIL"], os.environ["ADMIN_PASSWORD"]

async def shot(pg, name, wait=400):
    await pg.wait_for_timeout(wait)
    await pg.screenshot(path=f"{OUT}/{name}.jpg", type="jpeg", quality=92)

async def main():
    async with async_playwright() as p:
        b = await p.chromium.launch()
        pg = await b.new_page(viewport={"width": 1440, "height": 810}, device_scale_factor=2)
        await pg.goto(B + "/login")
        await shot(pg, "s01_login")
        await pg.fill("#email", EMAIL)
        await pg.fill("#password", PW)
        await shot(pg, "s02_login_filled", 200)
        await pg.click("button.submit")
        await pg.wait_for_url(B + "/")
        await shot(pg, "s03_dashboard", 2500)
        await pg.goto(B + "/ui/roles")
        await shot(pg, "s04_roles", 800)
        await pg.locator("table").first.scroll_into_view_if_needed()
        await pg.mouse.wheel(0, 520)
        await shot(pg, "s04b_roles_table", 600)
        await pg.goto(B + "/ui/engineers")
        await pg.fill("input[name=github_username]", "sample-platform-eng")
        await pg.fill("input[name=linkedin_url]", "https://www.linkedin.com/in/sample-platform-eng")
        await shot(pg, "s05_engineer_submit", 300)
        await pg.click("form[action='/ui/engineers'] button")
        await shot(pg, "s06_engineer_pending", 150)
        await pg.wait_for_selector("text=Profile card", timeout=20000)
        await shot(pg, "s07_profile", 800)
        btn = pg.locator("#panel-inner button[hx-post$='/match']")
        await btn.click()
        await shot(pg, "s08_matching", 200)
        await pg.wait_for_selector("[id^=match-]", timeout=20000)
        await pg.wait_for_timeout(800)
        await pg.locator("[id^=match-]").first.scroll_into_view_if_needed()
        await pg.mouse.wheel(0, 160)
        await shot(pg, "s09_matches", 500)
        await pg.goto(B + "/review")
        await shot(pg, "s10_review", 800)
        first = pg.locator("[id^=match-]").first
        mid = await first.get_attribute("id")
        await first.locator("button:has-text('Approve')").click()
        await pg.wait_for_timeout(1200)
        await pg.locator(f"#{mid}").scroll_into_view_if_needed()
        await shot(pg, "s11_approved", 500)
        second = pg.locator("[id^=match-]:has(button:has-text('Approve'))").first
        sid = await second.get_attribute("id")
        await second.locator("button.danger").click()
        await pg.wait_for_timeout(900)
        await pg.locator(f"#{sid}").scroll_into_view_if_needed()
        await shot(pg, "s12_reject_needs_reason", 400)
        await pg.locator(f"#{sid} input[name=reason]").fill("Wants remote only; this role is on-site")
        await shot(pg, "s12b_reason_typed", 200)
        await pg.locator(f"#{sid} button.danger").click()
        await pg.wait_for_timeout(900)
        await pg.locator(f"#{sid}").scroll_into_view_if_needed()
        await shot(pg, "s13_rejected", 400)
        await pg.goto(B + "/ui/drafts")
        await shot(pg, "s14_drafts", 600)
        await pg.goto(B + "/ui/evals")
        await shot(pg, "s15_evals", 600)
        await pg.goto(B + "/")
        await shot(pg, "s16_activity", 2500)
        await pg.goto(B + "/docs")
        await shot(pg, "s17_docs", 2500)
        await b.close()
asyncio.run(main())
