"""Attach demo-website URLs to selected knowledge base documents for demoing clickable citations.

Usage (from nhom-02/backend):
    uv run python ../tools/seed_citation_urls.py

The URLs point to the info pages of the demo websites in ``demo/`` (served by ``node demo/serve.mjs``
on http://localhost:5500 by default). Set ``DEMO_SITE_BASE`` to use another host, e.g.
``DEMO_SITE_BASE=https://demo.bizcare.vn``.

Notice: Only a subset of documents get URLs; the remaining documents intentionally have no URL
so you can demo BOTH:
  1. Clickable links that open the matching page on the business website (with URL)
  2. Verified "Tài liệu nội bộ" cards with expandable verbatim quotes (without URL)
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

BACKEND_SRC = Path(__file__).resolve().parents[1] / "backend" / "src"
if str(BACKEND_SRC) not in sys.path:
    sys.path.insert(0, str(BACKEND_SRC))

from services.knowledge.document_store import DocumentStore  # noqa: E402

DEMO_SITE_BASE = os.environ.get("DEMO_SITE_BASE", "http://localhost:5500").rstrip("/")
MOC_MIEN = f"{DEMO_SITE_BASE}/moc-mien/chinh-sach"
IRON_VIET = f"{DEMO_SITE_BASE}/iron-viet/chinh-sach"

# Selected documents to attach demo-website URLs to.
# Other documents (e.g. 01-gioi-thieu-moc-mien.md, 03-faq-tong-hop.md, 08-cam-ket-do-tuoi.md,
# faq_common.md) are intentionally left WITHOUT a URL to demonstrate the "Tài liệu nội bộ" UX.
SEED_URLS: dict[str, dict[str, str]] = {
    "moc-mien-florist": {
        "02-chi-nhanh-gio-mo-cua.md": f"{MOC_MIEN}/chi-nhanh.html",
        "05-giao-hang-khung-gio-phi-ship.md": f"{MOC_MIEN}/giao-hang.html",
        "07-chinh-sach-doi-tra.md": f"{MOC_MIEN}/doi-tra.html",
        "09-chinh-sach-hoan-tien.md": f"{MOC_MIEN}/hoan-tien.html",
        "25-bang-gia-san-pham.csv": f"{MOC_MIEN}/bang-gia.html",
    },
    "iron-viet-fitness": {
        "policy_refund.md": f"{IRON_VIET}/hoan-tien.html",
        "policy_cancellation.md": f"{IRON_VIET}/huy-lich.html",
        "pricing_pt_packages.pdf": f"{IRON_VIET}/goi-pt.html",
        "membership_plans.csv": f"{IRON_VIET}/goi-tap.html",
    },
}


def main() -> int:
    store = DocumentStore(timeout=5.0, max_attempts=2)
    updated = 0
    skipped = 0

    for workspace_id, mapping in SEED_URLS.items():
        print(f"\n=== Workspace: {workspace_id} ===")
        index = store.get_index(workspace_id)
        existing_ids = {d.doc_id for d in index.documents}

        for filename, url in mapping.items():
            # Match exact doc_id or suffix (e.g. "knowledge/02-chi-nhanh-gio-mo-cua.md")
            matched = next(
                (doc_id for doc_id in existing_ids if doc_id == filename or doc_id.endswith(f"/{filename}")),
                None,
            )
            if matched is None:
                print(f"  [SKIP] Not found in S3 index: {filename}")
                skipped += 1
                continue

            store.update_document_metadata(
                workspace_id=workspace_id,
                doc_id=matched,
                source_url=url,
                actor="demo_seed",
            )
            print(f"  [OK]   {matched} -> {url}")
            updated += 1

    print(f"\nDone: {updated} updated, {skipped} skipped.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
