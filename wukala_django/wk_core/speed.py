"""GPU / speed diagnostic (ported from wukala/speed.py, M123).

Ollama's /api/ps lists loaded models with `size` (total bytes) and
`size_vram` (bytes on the GPU). size_vram == 0 means pure CPU, which is
the usual reason a local run feels frozen. Read-only, talks only to the
model server already configured (no new network target).
"""

from __future__ import annotations

import json
import urllib.request
from typing import Dict, List


def normalize_base(url: str) -> str:
    """Root URL of the Ollama server, without a trailing /v1 or slash.

    Lives here because the setup wizard it came from (initwiz) is not ported
    yet; doctor needs it to reach /api/ps from the OpenAI-style base URL.
    """
    url = (url or "").strip().rstrip("/")
    if url.endswith("/v1"):
        url = url[:-3]
    return url


def fetch_ps(base_url: str, timeout: float = 3.0) -> List[dict]:
    root = normalize_base(base_url)
    with urllib.request.urlopen(urllib.request.Request(f"{root}/api/ps"), timeout=timeout) as r:
        data = json.loads(r.read().decode("utf-8"))
    return list(data.get("models", []))


def classify(models: List[dict]) -> List[Dict[str, object]]:
    """One row per loaded model: name, gpu_pct, verdict (gpu|partial|cpu)."""
    rows = []
    for m in models:
        size = int(m.get("size") or 0)
        vram = int(m.get("size_vram") or 0)
        pct = round(100 * vram / size) if size else 0
        verdict = "cpu" if vram == 0 else ("gpu" if pct >= 95 else "partial")
        rows.append({"name": m.get("name", "?"), "gpu_pct": pct, "verdict": verdict})
    return rows


def advice_ar(rows: List[Dict[str, object]]) -> List[str]:
    if not rows:
        return ["مفيش موديل محمّل دلوقتي. شغّل جولة أو smoke وبعدين ادخل doctor تاني عشان نشوف GPU."]
    out = []
    for r in rows:
        v = r["verdict"]
        if v == "cpu":
            out.append(
                f"{r['name']}: شغال على CPU بس (0% على الـ GPU). ده سبب البطء. جرّب موديل "
                "أصغر يتحمّل في 4GB، أو تأكد من درايفر NVIDIA، وشغّل `wukala smoke --fast` "
                "عشان نداءات أقل."
            )
        elif v == "partial":
            out.append(
                f"{r['name']}: {r['gpu_pct']}% بس على الـ GPU والباقي على CPU، فهيبقى أبطأ. "
                "موديل أصغر أو كوانتايز أقل يدخل كله في الـ VRAM."
            )
        else:
            out.append(
                f"{r['name']}: على الـ GPU ({r['gpu_pct']}%). لو لسه بطيء فالمشكلة في عدد "
                "النداءات: جرّب `wukala smoke --fast` أو اقفل toggles زي debate/CoVe في pipeline."
            )
    return out
