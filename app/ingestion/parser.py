import re
import subprocess
import tempfile
from pathlib import Path

from app.core.constants import PARSER_TIMEOUT_SECONDS
from app.ingestion.storage import sanitize_filename


def parse_pdf(file_bytes: bytes, filename: str) -> dict:
    """PDF bytes -> clean markdown via marker-pdf CLI subprocess."""
    with tempfile.TemporaryDirectory() as tmp:
        # The filename comes from the uploaded object key and is written to
        # disk here, so it is sanitised again rather than trusted.
        input_path = Path(tmp) / sanitize_filename(filename)
        input_path.write_bytes(file_bytes)
        output_dir = Path(tmp) / "out"
        output_dir.mkdir()

        # Subprocess isolation: marker loads heavy models; a crash
        # kills the subprocess, not your worker.
        subprocess.run(
            ["marker_single", str(input_path), "--output_dir", str(output_dir)],
            check=True, capture_output=True, timeout=PARSER_TIMEOUT_SECONDS,
        )

        md_files = list(output_dir.rglob("*.md"))
        if not md_files:
            raise RuntimeError("marker-pdf produced no output")
        raw = md_files[0].read_text(encoding="utf-8")

    text = _clean_markdown(raw)
    title_match = re.search(r"^#\s+(.+)$", text, re.MULTILINE)
    return {
        "text": text,
        "metadata": {
            "title": title_match.group(1).strip() if title_match else filename,
            "char_count": len(text),
        },
    }


def _clean_markdown(text: str) -> str:
    text = re.sub(r"\n{3,}", "\n\n", text)          # collapse blank runs
    text = re.sub(r"^Page \d+ of \d+$", "", text, flags=re.MULTILINE)
    text = re.sub(r"[•▪◦]", "-", text)              # normalize bullets
    return text.strip()