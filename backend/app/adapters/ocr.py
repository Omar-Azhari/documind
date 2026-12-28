"""OCR adapter. Optional: uses the `tesseract` CLI when it is installed, otherwise reports unavailable.

Nothing here downloads models or calls a network service. Without Tesseract, image-only pages are routed to
human review with the reason "OCR unavailable" instead of being silently treated as empty.
"""

from __future__ import annotations

import csv
import io
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Protocol

from app.core.config import get_settings


@dataclass
class OcrWord:
    text: str
    left: float
    top: float
    width: float
    height: float
    confidence: float  # 0-100 as reported by Tesseract


class OcrEngine(Protocol):
    name: str
    available: bool

    def recognise(self, png: bytes, timeout: int) -> list[OcrWord]: ...


class NoOcr:
    name = "none"
    available = False

    def recognise(self, png: bytes, timeout: int) -> list[OcrWord]:
        raise RuntimeError("OCR is not available on this deployment")


class TesseractOcr:
    name = "tesseract"
    available = True

    def __init__(self, cmd: str) -> None:
        self.cmd = cmd

    def recognise(self, png: bytes, timeout: int) -> list[OcrWord]:
        with tempfile.TemporaryDirectory() as tmp:
            img = Path(tmp) / "page.png"
            img.write_bytes(png)
            proc = subprocess.run(  # noqa: S603 - fixed binary, no shell, arguments we construct
                [self.cmd, str(img), "stdout", "-l", "eng", "--psm", "3", "tsv"],
                capture_output=True,
                text=True,
                timeout=timeout,
                check=True,
            )
        words: list[OcrWord] = []
        for row in csv.DictReader(io.StringIO(proc.stdout), delimiter="\t"):
            text = (row.get("text") or "").strip()
            if row.get("level") != "5" or not text:
                continue
            words.append(
                OcrWord(
                    text,
                    float(row["left"]),
                    float(row["top"]),
                    float(row["width"]),
                    float(row["height"]),
                    float(row.get("conf") or 0),
                )
            )
        return words


@lru_cache
def get_ocr() -> OcrEngine:
    s = get_settings()
    if s.ocr_provider == "none":
        return NoOcr()
    cmd = s.tesseract_cmd or shutil.which("tesseract")
    if cmd:
        return TesseractOcr(cmd)
    return NoOcr()
