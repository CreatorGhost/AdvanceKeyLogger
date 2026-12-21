"""Generate E2E test fixtures (images with EXIF, carriers, sample files).

Usage: python tests/e2e/fixtures_gen.py [output_dir]

Produces:
  carrier-with-exif.jpg  JPEG with EXIF Make/Model/Software tags (scrubber test)
  carrier.png            plain PNG (Carrier Studio)
  tiny.png               small PNG (capacity limit test)
  carrier.mp4            3 s test video if ffmpeg is available (Carrier Studio)
  payload-sample.bin     10 KB random payload
  upload-small.txt       small text file (file_upload)
  upload-big.bin         3 MB random file (transfer cap/truncate test)
  secret-notes.txt       fixture for file_upload from the desktop
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

from PIL import Image


def main() -> int:
    out = Path(sys.argv[1] if len(sys.argv) > 1 else "tests/e2e/fixtures").expanduser()
    out.mkdir(parents=True, exist_ok=True)

    img = Image.new("RGB", (800, 600), (40, 90, 160))
    exif = Image.Exif()
    exif[0x010F] = "TestCam"
    exif[0x0110] = "Model X"
    exif[0x0131] = "AKL fixture"
    img.save(out / "carrier-with-exif.jpg", exif=exif, quality=85)
    img.save(out / "carrier.png")
    Image.new("RGB", (320, 240), (200, 60, 60)).save(out / "tiny.png")

    (out / "payload-sample.bin").write_bytes(os.urandom(10 * 1024))
    (out / "upload-small.txt").write_text("file upload test content\n" * 20)
    (out / "upload-big.bin").write_bytes(os.urandom(3 * 1024 * 1024))
    (out / "secret-notes.txt").write_text("fixture file for file_upload test\n")

    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg:
        subprocess.run(
            [
                ffmpeg,
                "-y",
                "-loglevel",
                "error",
                "-f",
                "lavfi",
                "-i",
                "testsrc=duration=3:size=640x360:rate=24",
                "-pix_fmt",
                "yuv420p",
                str(out / "carrier.mp4"),
            ],
            check=False,
        )
    print(f"fixtures written to {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
