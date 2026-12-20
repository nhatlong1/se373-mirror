"""Attach GitHub source URLs to selected knowledge base documents for demoing clickable citations.

Usage (from nhom-02/backend):
    uv run python ../tools/seed_citation_urls.py

Notice: Only a subset of documents get URLs; the remaining documents intentionally have no URL
so you can demo BOTH:
  1. Clickable external GitHub links (with URL)
  2. Verified "Tài liệu nội bộ" cards with expandable verbatim quotes (without URL)
"""

from __future__ import annotations

import sys
from pathlib import Path

BACKEND_SRC = Path(__file__).resolve().parents[1] / "backend" / "src"
if str(BACKEND_SRC) not in sys.path:
    sys.path.insert(0, str(BACKEND_SRC))

from services.knowledge.document_store import DocumentStore  # noqa: E402

GITHUB_DATA_BASE = "https://github.com/UIT-SE373/data/blob/main"

# Selected documents to attach public GitHub URLs to.
# Other documents (e.g. 01-gioi-thieu-moc-mien.md, 03-faq-tong-hop.md, 08-cam-ket-do-tuoi.md,
# faq_common.md) are intentionally left WITHOUT a URL to demonstrate the "Tài liệu nội bộ" UX.
SEED_URLS: dict[str, dict[str, str]] = {
    "moc-mien-florist": {
        "02-chi-nhanh-gio-mo-cua.md": f"{GITHUB_DATA_BASE}/moc-mien-florist/knowledge/02-chi-nhanh-gio-mo-cua.md",
        "05-giao-hang-khung-gio-phi-ship.md": (
            f"{GITHUB_DATA_BASE}/moc-mien-florist/knowledge/05-giao-hang-khung-gio-phi-ship.md"
        ),
        "07-chinh-sach-doi-tra.md": f"{GITHUB_DATA_BASE}/moc-mien-florist/knowledge/07-chinh-sach-doi-tra.md",
        "09-chinh-sach-hoan-tien.md": f"{GITHUB_DATA_BASE}/moc-mien-florist/knowledge/09-chinh-sach-hoan-tien.md",
        "25-bang-gia-san-pham.csv": f"{GITHUB_DATA_BASE}/moc-mien-florist/knowledge/25-bang-gia-san-pham.csv",
    },
    "iron-viet-fitness": {
        "policy_refund.md": f"{GITHUB_DATA_BASE}/gym_center/knowledge_base/policy_refund.md",
        "policy_cancellation.md": f"{GITHUB_DATA_BASE}/gym_center/knowledge_base/policy_cancellation.md",
        "pricing_pt_packages.pdf": f"{GITHUB_DATA_BASE}/gym_center/knowledge_base/pricing_pt_packages.pdf",
        "membership_plans.csv": f"{GITHUB_DATA_BASE}/gym_center/knowledge_base/membership_plans.csv",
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
