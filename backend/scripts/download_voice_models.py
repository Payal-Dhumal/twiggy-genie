"""Download the lightweight Piper English voice model (~60 MB) for local CPU TTS."""

from __future__ import annotations

from pathlib import Path
from urllib.request import urlretrieve

ROOT_DIR = Path(__file__).resolve().parents[2]
VOICE_DIR = ROOT_DIR / "models" / "piper"

BASE_URL = "https://huggingface.co/rhasspy/piper-voices/resolve/v1.0.0/en/en_US/lessac/medium"
FILES = [
    "en_US-lessac-medium.onnx",
    "en_US-lessac-medium.onnx.json",
]


def main() -> None:
    VOICE_DIR.mkdir(parents=True, exist_ok=True)
    for name in FILES:
        dest = VOICE_DIR / name
        if dest.exists():
            print(f"Already downloaded: {dest}")
            continue
        url = f"{BASE_URL}/{name}"
        print(f"Downloading {url} -> {dest} ...")
        urlretrieve(url, dest)  # noqa: S310
    print("Piper voice model ready.")


if __name__ == "__main__":
    main()
