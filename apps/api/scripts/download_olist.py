"""Download the Olist e-commerce dataset, pinned and verified, into ``data/raw/olist``.

From ``apps/api``::

    uv run python scripts/download_olist.py

What it checks, in order:

1. The dataset's licence, read from Kaggle's metadata, is still CC BY-NC-SA 4.0.
   Anything else stops the script: the licence decides whether this project
   may use the data at all.
2. The archive is the pinned version and its SHA-256 matches, so every result
   in this repository is reproducible from exactly the same bytes.
3. Only the expected file names are extracted. Nothing else in the archive is
   written, whatever its path.

No account or key is needed: the dataset is public. The data itself is never
committed (``data/raw/`` is ignored). It is published by Olist under
CC BY-NC-SA 4.0: https://www.kaggle.com/datasets/olistbr/brazilian-ecommerce
"""

import argparse
import hashlib
import io
import json
import sys
import urllib.request
import zipfile
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

DATASET = "olistbr/brazilian-ecommerce"
VERSION = 2
LICENCE = "CC BY-NC-SA 4.0"
SHA256 = "967e41e04fc306fe604e2a693f488995a8b41e5047418f8a5c8e4abd6deca784"
VIEW_URL = f"https://www.kaggle.com/api/v1/datasets/view/{DATASET}"
DOWNLOAD_URL = (
    f"https://www.kaggle.com/api/v1/datasets/download/{DATASET}?datasetVersionNumber={VERSION}"
)
PAGE_URL = f"https://www.kaggle.com/datasets/{DATASET}"
FILES = frozenset(
    {
        "olist_customers_dataset.csv",
        "olist_geolocation_dataset.csv",
        "olist_order_items_dataset.csv",
        "olist_order_payments_dataset.csv",
        "olist_order_reviews_dataset.csv",
        "olist_orders_dataset.csv",
        "olist_products_dataset.csv",
        "olist_sellers_dataset.csv",
        "product_category_name_translation.csv",
    }
)
DEFAULT_TARGET = Path(__file__).resolve().parents[3] / "data" / "raw" / "olist"

Fetch = Callable[[str], bytes]


class DownloadRefusedError(RuntimeError):
    """The source is not what this project was built and licensed against."""


def fetch(url: str) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": "driftline-dataset-fetch"})  # noqa: S310 - fixed https URLs above
    with urllib.request.urlopen(request, timeout=300) as response:  # noqa: S310
        body: bytes = response.read()
    return body


def check_licence(metadata: dict[str, object]) -> None:
    licence = metadata.get("licenseName")
    if licence != LICENCE:
        raise DownloadRefusedError(
            f"the dataset's licence is now {licence!r}, not {LICENCE!r}; review it before use"
        )


def extract(archive: bytes, target: Path) -> list[str]:
    """Write the expected files, and only those, into ``target``."""
    target.mkdir(parents=True, exist_ok=True)
    written = []
    with zipfile.ZipFile(io.BytesIO(archive)) as bundle:
        names = {info.filename for info in bundle.infolist()}
        missing = FILES - names
        if missing:
            raise DownloadRefusedError(f"the archive lacks {sorted(missing)}")
        for name in sorted(FILES):
            (target / name).write_bytes(bundle.read(name))
            written.append(name)
    return written


def is_current(target: Path) -> bool:
    source = target / "SOURCE.json"
    if not source.exists() or not all((target / name).exists() for name in FILES):
        return False
    recorded = json.loads(source.read_text(encoding="utf-8"))
    return bool(recorded.get("sha256") == SHA256)


def download(target: Path, get: Fetch = fetch, *, force: bool = False) -> Path:
    """Fetch, verify and extract. Returns the folder holding the files."""
    if is_current(target) and not force:
        print(f"already present and verified: {target}")
        return target

    metadata = json.loads(get(VIEW_URL))
    check_licence(metadata)

    archive = get(DOWNLOAD_URL)
    digest = hashlib.sha256(archive).hexdigest()
    if digest != SHA256:
        raise DownloadRefusedError(f"archive SHA-256 is {digest}, expected {SHA256}")

    files = extract(archive, target)
    source = {
        "dataset": DATASET,
        "title": metadata.get("title"),
        "owner": metadata.get("ownerName"),
        "page": PAGE_URL,
        "version": VERSION,
        "licence": LICENCE,
        "sha256": SHA256,
        "bytes": len(archive),
        "files": files,
        "retrieved_at": datetime.now(UTC).isoformat(timespec="seconds"),
    }
    (target / "SOURCE.json").write_text(json.dumps(source, indent=2) + "\n", encoding="utf-8")
    print(f"{len(files)} files, {len(archive):,} bytes, licence {LICENCE}: {target}")
    return target


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Download the pinned Olist dataset")
    parser.add_argument("--target", type=Path, default=DEFAULT_TARGET)
    parser.add_argument("--force", action="store_true", help="download even if present")
    args = parser.parse_args(argv)
    try:
        download(args.target, force=args.force)
    except DownloadRefusedError as refused:
        print(f"refused: {refused}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
