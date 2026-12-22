"""Download and extract the Twiggy Genie dataset into data/twiggy_genie_v1/."""

from __future__ import annotations

import io
import zipfile
from pathlib import Path
from urllib.request import urlopen

DATASET_URL = "https://d2ufls9ug2ki79.cloudfront.net/uploaded/1797832421911-twiggy_genie_v1.zip"
ROOT_DIR = Path(__file__).resolve().parents[2]
DATA_DIR = ROOT_DIR / "data"


def main() -> None:
    target = DATA_DIR / "twiggy_genie_v1"
    if (target / "restaurants.json").exists() and (target / "dishes.json").exists():
        print(f"Dataset already present at {target}")
        return
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    print(f"Downloading {DATASET_URL} ...")
    with urlopen(DATASET_URL) as resp:  # noqa: S310
        raw = resp.read()
    with zipfile.ZipFile(io.BytesIO(raw)) as zf:
        zf.extractall(DATA_DIR)
    print(f"Extracted dataset to {target}")


if __name__ == "__main__":
    main()
