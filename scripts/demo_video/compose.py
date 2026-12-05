"""Compose every still of the demo video as a 1920x1080 JPEG (screenshot + caption, or a title card)."""

import asyncio
import json
import sys
from pathlib import Path

from playwright.async_api import async_playwright

ROOT = Path(__file__).parent
SHOTS = ROOT / "shots"
FRAMES = ROOT / "frames"
FRAMES.mkdir(exist_ok=True)
SCENES = json.loads((ROOT / "scenes.json").read_text())

CSS = """
*{box-sizing:border-box;margin:0;padding:0}
body{width:1920px;height:1080px;overflow:hidden;font-family:Inter,sans-serif;color:#fff;
     background:radial-gradient(1200px 700px at 20% 10%,#1d3b2e 0%,#10231b 55%,#0b1813 100%)}
.shot{position:absolute;left:170px;top:36px;width:1580px;height:889px;border-radius:14px;overflow:hidden;
      box-shadow:0 30px 80px rgba(0,0,0,.55),0 0 0 1px rgba(255,255,255,.08);background:#f6f5f1}
.shot img{width:100%;height:100%;object-fit:cover;object-position:top}
.shot.contain img{object-fit:contain;background:#f6f5f1}
.cap{position:absolute;left:170px;right:170px;top:950px;display:flex;align-items:center;gap:22px}
.num{flex:none;font-weight:700;font-size:22px;letter-spacing:1px;color:#9fd3b8;border:1.5px solid #4f8a6d;
     border-radius:999px;padding:6px 14px}
.txt{font-size:33px;line-height:1.25;font-weight:500;letter-spacing:-.2px}
.txt b{color:#b9f0d2;font-weight:700}
.brand{position:absolute;right:170px;top:960px;display:none}
.card{position:absolute;inset:0;display:flex;flex-direction:column;justify-content:center;padding:0 200px}
.kick{font-size:24px;letter-spacing:4px;text-transform:uppercase;color:#9fd3b8;font-weight:600;margin-bottom:26px}
.h1{font-size:92px;font-weight:700;letter-spacing:-2.5px;line-height:1.02}
.sub{font-size:36px;color:#cfe5d9;margin-top:30px;line-height:1.35;max-width:1400px;font-weight:400}
.foot{position:absolute;left:200px;bottom:90px;font-size:26px;color:#9fd3b8}
.list{margin-top:44px;display:grid;grid-template-columns:1fr 1fr;gap:22px 60px;max-width:1500px}
.list div{font-size:32px;color:#e8f4ee;display:flex;gap:16px;align-items:baseline}
.list div span{color:#6fd39f;font-weight:700}
"""


def page_for(scene: dict, still) -> str:
    zoom = ""
    if isinstance(still, dict):
        zoom = f' style="transform:scale({still["zoom"]});transform-origin:{still["origin"]}"'
        still = still["src"]
    kind = scene.get("kind", "shot")
    if kind == "card":
        items = "".join(f"<div><span>✓</span>{x}</div>" for x in scene.get("list", []))
        return f"""<div class="card"><div class="kick">{scene.get('kicker','')}</div>
          <div class="h1">{scene['title']}</div>
          {f'<div class="sub">{scene["sub"]}</div>' if scene.get('sub') else ''}
          {f'<div class="list">{items}</div>' if items else ''}</div>
          {f'<div class="foot">{scene["foot"]}</div>' if scene.get('foot') else ''}"""
    contain = " contain" if scene.get("contain") else ""
    import base64
    data = base64.b64encode((SHOTS / still).read_bytes()).decode()
    mime = "image/png" if still.endswith(".png") else "image/jpeg"
    return f"""<div class="shot{contain}"><img src="data:{mime};base64,{data}"{zoom}></div>
      <div class="cap"><div class="num">{scene['num']}</div><div class="txt">{scene['caption']}</div></div>"""


async def main(only: list[str]) -> None:
    async with async_playwright() as p:
        b = await p.chromium.launch()
        pg = await b.new_page(viewport={"width": 1920, "height": 1080})
        for s in SCENES:
            if only and s["id"] not in only:
                continue
            stills = s.get("stills") or [None]
            for i, still in enumerate(stills):
                html = f"<html><head><style>{CSS}</style></head><body>{page_for(s, still)}</body></html>"
                await pg.set_content(html)
                await pg.wait_for_load_state("networkidle")
                await pg.evaluate("document.fonts.ready")
                await pg.screenshot(path=str(FRAMES / f"{s['id']}_{i}.jpg"), type="jpeg", quality=92)
        await b.close()


asyncio.run(main(sys.argv[1:]))
