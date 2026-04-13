from __future__ import annotations

import json
from pathlib import Path

import httpx


BASE_DIR = Path(__file__).resolve().parent.parent
MANIFEST_PATH = BASE_DIR / "demo" / "manifest.json"
API_BASE = "http://127.0.0.1:8000"
SITE_BASE = "http://127.0.0.1:8766"


def main() -> None:
    manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    for case in manifest:
        document_path = BASE_DIR / case["document_path"]
        with document_path.open("rb") as file_handle:
            response = httpx.post(
                f"{API_BASE}/cases",
                data={
                    "merchant_name": case["merchant_name"],
                    "business_description": case["business_description"],
                    "website_url": f"{SITE_BASE}{case['website_path']}",
                    "category": case["category"],
                },
                files={"files": (document_path.name, file_handle, "text/plain")},
                timeout=30,
            )
        print(case["slug"], response.status_code, response.json())


if __name__ == "__main__":
    main()
