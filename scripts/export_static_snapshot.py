"""Export live Auto-Commerce Studio data into frontend/public/snapshot.json
and copy active product images into frontend/public/pages-media/ for GitHub Pages.
"""

from __future__ import annotations

import datetime as dt
import json
import os
from pathlib import Path
import shutil
import sys

ROOT = Path(__file__).resolve().parent.parent
BACKEND_DIR = ROOT / "backend"
FRONTEND_PUBLIC = ROOT / "frontend" / "public"
GENERATED_DIR = FRONTEND_PUBLIC / "generated"
PAGES_MEDIA_DIR = FRONTEND_PUBLIC / "pages-media"
SNAPSHOT_PATH = FRONTEND_PUBLIC / "snapshot.json"

os.chdir(BACKEND_DIR)
sys.path.insert(0, str(BACKEND_DIR))

from fastapi.testclient import TestClient  # noqa: E402
from app.main import app  # noqa: E402


def _rewrite_media_refs(obj, copied_names: set[str]):
    import re

    if isinstance(obj, str):
        for name in copied_names:
            obj = re.sub(
                rf"/generated/{re.escape(name)}(\?v=\d+)?",
                f"/pages-media/{name}",
                obj,
            )
        return obj
    if isinstance(obj, list):
        return [_rewrite_media_refs(x, copied_names) for x in obj]
    if isinstance(obj, dict):
        return {k: _rewrite_media_refs(v, copied_names) for k, v in obj.items()}
    return obj


def _sanitize_public_specs(specs: dict) -> dict:
    if not isinstance(specs, dict):
        return {}
    hidden = ("공급사ID", "도매매원문링크")
    return {k: v for k, v in specs.items() if k not in hidden}


def main() -> None:
    # Prepare clean pages-media directory
    if PAGES_MEDIA_DIR.exists():
        shutil.rmtree(PAGES_MEDIA_DIR)
    PAGES_MEDIA_DIR.mkdir(parents=True, exist_ok=True)

    client = TestClient(app)

    dashboards = {}
    for period in ("daily", "weekly", "monthly"):
        r = client.get(f"/api/dashboard/summary?period={period}")
        r.raise_for_status()
        dashboards[period] = r.json()

    products = client.get("/api/products").json()
    sourcing_schedule = client.get("/api/products/sourcing/schedule-status").json()
    orders = client.get("/api/orders").json()
    cs_tickets = client.get("/api/cs/tickets").json()

    copied_names: set[str] = set()
    contents: dict[str, dict] = {}

    for p in products:
        p["specs"] = _sanitize_public_specs(p.get("specs") or {})
        pid = p["id"]
        code = str(p.get("supplier_product_code") or "").strip()
        if code and GENERATED_DIR.exists():
            for f in GENERATED_DIR.glob(f"{code}_sec_*"):
                if f.is_file() and f.suffix.lower() in (".jpg", ".jpeg", ".png", ".webp"):
                    shutil.copy2(f, PAGES_MEDIA_DIR / f.name)
                    copied_names.add(f.name)

        cr = client.get(f"/api/contents/{pid}")
        if cr.status_code == 200:
            contents[pid] = cr.json()

    # Rewrite /generated/... -> /pages-media/... so GitHub Pages serves curated images cleanly
    contents = _rewrite_media_refs(contents, copied_names)
    products = _rewrite_media_refs(products, copied_names)

    kst_now = (dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=9)).strftime(
        "%Y-%m-%d %H:%M KST"
    )
    snapshot = {
        "exported_at_kst": kst_now,
        "dashboards": dashboards,
        "products": products,
        "sourcing_schedule": sourcing_schedule,
        "contents": contents,
        "orders": orders,
        "cs_tickets": cs_tickets,
    }

    SNAPSHOT_PATH.write_text(
        json.dumps(snapshot, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(
        f"Exported {SNAPSHOT_PATH} ({SNAPSHOT_PATH.stat().st_size:,} bytes) | "
        f"products={len(products)}, contents={len(contents)}, media_files={len(copied_names)}"
    )


if __name__ == "__main__":
    main()
