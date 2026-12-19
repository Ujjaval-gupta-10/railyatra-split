"""Streaming downloader for the open-source DataMeet Indian Railways dataset."""

from __future__ import annotations

import argparse
from pathlib import Path

import httpx

BASE_URL = "https://raw.githubusercontent.com/datameet/railways/master"
FILES = ("stations.json", "trains.json", "schedules.json")


def download_dataset(out_dir: Path) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    for name in FILES:
        dest = out_dir / name
        print(f"Downloading {name}...")
        with httpx.stream("GET", f"{BASE_URL}/{name}", timeout=120.0, follow_redirects=True) as resp:
            resp.raise_for_status()
            with open(dest, "wb") as f:
                for chunk in resp.iter_bytes(chunk_size=65536):
                    f.write(chunk)
        print(f"Saved {dest} ({dest.stat().st_size:,} bytes)")


def main() -> None:
    parser = argparse.ArgumentParser(description="Download DataMeet railways JSON files.")
    parser.add_argument("--out-dir", type=Path, required=True)
    args = parser.parse_args()
    download_dataset(args.out_dir)


if __name__ == "__main__":
    main()
