# Demo video pipeline

Rebuilds `docs/demo.mp4` from the running app, no screen recorder needed.

```bash
pip install playwright && playwright install chromium     # plus ffmpeg on PATH
# fresh stack: seed roles, then submit + match sample-data-eng and sample-ios-dev so the queue has items
ADMIN_EMAIL=... ADMIN_PASSWORD=... python capture.py      # Playwright drives the real UI -> shots/*.jpg
python compose.py                                          # screenshot + caption cards -> frames/*.jpg (1920x1080)
python render.py                                           # one H.264 file per scene, crossfades inside, concat -> docs/demo.mp4
```

Edit captions, durations and zooms in `scenes.json`; `python compose.py <scene_id> && python render.py <scene_id>` re-renders one scene.
