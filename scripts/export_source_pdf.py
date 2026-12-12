#!/usr/bin/env python3
"""Export the tracked SINTU text source tree into a searchable PDF codebook.

This exports source that exists in the checked-out Git revision; it does not
claim that listed features are complete or runtime-verified. Secrets, local
configuration, databases, media, build output, and binary files are excluded.
Requires: python -m pip install reportlab
"""
from __future__ import annotations

import argparse
import hashlib
import os
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EXCLUDED_PARTS = {
    ".git", ".venv", "venv", "node_modules", "__pycache__", ".pytest_cache",
    ".mypy_cache", ".ruff_cache", "dist", "build", "coverage", ".idea", ".gradle",
}
EXCLUDED_NAMES = {
    ".env", ".env.local", ".env.production", "production_runtime.sqlite3",
    "sintu_termux_bridge.sqlite3", "sintu_earnings.sqlite3",
}
EXCLUDED_SUFFIXES = {
    ".db", ".sqlite", ".sqlite3", ".mp4", ".mkv", ".mov", ".webm", ".mp3",
    ".wav", ".ogg", ".flac", ".onnx", ".pt", ".pth", ".safetensors", ".ckpt",
    ".bin", ".apk", ".aab", ".jpg", ".jpeg", ".png", ".webp", ".gif", ".pdf",
    ".zip", ".gz", ".tar", ".7z", ".pyc", ".so", ".dll", ".dylib", ".class",
}
TEXT_SUFFIXES = {
    ".py", ".sh", ".bash", ".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx",
    ".html", ".css", ".json", ".yaml", ".yml", ".toml", ".ini", ".cfg",
    ".md", ".txt", ".xml", ".gradle", ".properties", ".kt", ".java", ".swift",
    ".sql", ".html", ".svg", ".gitignore", ".dockerignore", ".conf", ".service",
}
SECRET_MARKERS = ("-----BEGIN PRIVATE KEY-----", "-----BEGIN RSA PRIVATE KEY-----")


def git_files() -> list[Path]:
    proc = subprocess.run(
        ["git", "-C", str(ROOT), "ls-files", "-z"],
        check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    )
    paths = []
    for raw in proc.stdout.decode("utf-8", "surrogateescape").split("\0"):
        if not raw:
            continue
        rel = Path(raw)
        if rel.name.lower() in EXCLUDED_NAMES:
            continue
        if any(part.lower() in EXCLUDED_PARTS for part in rel.parts):
            continue
        if rel.suffix.lower() in EXCLUDED_SUFFIXES:
            continue
        if rel.name.lower().startswith((".env.", "id_rsa", "id_ed25519")):
            continue
        if rel.suffix.lower() not in TEXT_SUFFIXES and rel.name not in {
            "Dockerfile", "Makefile", "Procfile", "requirements.txt", "LICENSE",
        }:
            continue
        full = ROOT / rel
        if full.is_file() and not full.is_symlink():
            paths.append(rel)
    return sorted(paths, key=lambda p: str(p).lower())


def safe_text(path: Path) -> str | None:
    try:
        raw = path.read_bytes()
        if b"\0" in raw:
            return None
        text = raw.decode("utf-8")
    except (OSError, UnicodeDecodeError):
        return None
    if any(marker in text for marker in SECRET_MARKERS):
        return None
    # Avoid accidentally embedding common literal credential assignments.
    lines = []
    for line in text.splitlines():
        stripped = line.strip().lower()
        if any(key in stripped for key in (
            "openai_api_key=", "google_client_secret=", "youtube_client_secret=",
            "smtp_password=", "twilio_auth_token=", "secret_key=",
        )):
            lines.append("# [REDACTED: possible credential assignment]")
        else:
            lines.append(line)
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", default="SINTU_SOURCE_CODEBOOK.pdf")
    args = parser.parse_args()
    try:
        from reportlab.lib import colors
        from reportlab.lib.enums import TA_CENTER
        from reportlab.lib.pagesizes import A4
        from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
        from reportlab.lib.units import mm
        from reportlab.platypus import (
            SimpleDocTemplate, Paragraph, Spacer, PageBreak, Preformatted,
            Table, TableStyle, KeepTogether,
        )
    except ImportError:
        print("Missing reportlab. Install with: python -m pip install reportlab", file=sys.stderr)
        return 2

    try:
        revision = subprocess.check_output(
            ["git", "-C", str(ROOT), "rev-parse", "HEAD"], text=True
        ).strip()
        branch = subprocess.check_output(
            ["git", "-C", str(ROOT), "branch", "--show-current"], text=True
        ).strip()
    except subprocess.CalledProcessError:
        revision, branch = "unknown", "unknown"

    files = git_files()
    entries = []
    omitted = []
    for rel in files:
        content = safe_text(ROOT / rel)
        if content is None:
            omitted.append(str(rel))
            continue
        entries.append((str(rel), content))

    output = Path(args.output).expanduser()
    if not output.is_absolute():
        output = ROOT / output
    output.parent.mkdir(parents=True, exist_ok=True)

    styles = getSampleStyleSheet()
    title_style = ParagraphStyle(
        "CoverTitle", parent=styles["Title"], fontName="Helvetica-Bold",
        fontSize=24, leading=30, alignment=TA_CENTER, spaceAfter=14,
    )
    code_style = ParagraphStyle(
        "Code", fontName="Courier", fontSize=6.3, leading=7.6,
        leftIndent=0, rightIndent=0, spaceAfter=0,
    )
    heading_style = ParagraphStyle(
        "FileHeading", parent=styles["Heading2"], fontSize=10,
        leading=12, spaceBefore=6, spaceAfter=5, wordWrap="CJK",
    )
    small_style = ParagraphStyle(
        "Small", parent=styles["BodyText"], fontSize=8, leading=11,
    )
    story = [
        Spacer(1, 38 * mm),
        Paragraph("SINTU AI YOUTUBE STUDIO", title_style),
        Paragraph("Repository Source Codebook", styles["Heading1"]),
        Spacer(1, 8 * mm),
        Paragraph("A PDF export of tracked text/source files in the checked-out Git revision.", styles["BodyText"]),
        Spacer(1, 6 * mm),
        Paragraph(f"<b>Branch:</b> {branch}", small_style),
        Paragraph(f"<b>Commit:</b> {revision}", small_style),
        Paragraph(f"<b>Generated (UTC):</b> {datetime.now(timezone.utc).isoformat()}", small_style),
        Paragraph(f"<b>Included text files:</b> {len(entries)}", small_style),
        Paragraph(f"<b>Excluded/unsupported files:</b> {len(omitted)}", small_style),
        Spacer(1, 8 * mm),
        Paragraph(
            "Important: this document records source code present in this repository revision. "
            "It is not proof that every requested feature is implemented, integrated, or working. "
            "Binary assets, model weights, databases, media, local secrets, virtual environments, "
            "and generated build output are intentionally excluded. Use the repository itself as "
            "the authoritative editable source.",
            small_style,
        ),
        PageBreak(),
        Paragraph("File Index", styles["Heading1"]),
    ]
    index_rows = [["#", "Repository path"]]
    for i, (name, _) in enumerate(entries, 1):
        index_rows.append([str(i), name])
    index = Table(index_rows, colWidths=[12 * mm, 165 * mm], repeatRows=1)
    index.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#243447")),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
        ("FONTSIZE", (0, 0), (-1, -1), 7),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#f1f4f7")]),
        ("GRID", (0, 0), (-1, -1), 0.25, colors.HexColor("#ccd3da")),
        ("LEFTPADDING", (0, 0), (-1, -1), 4),
        ("RIGHTPADDING", (0, 0), (-1, -1), 4),
    ]))
    story.extend([index, PageBreak(), Paragraph("Source Files", styles["Heading1"])])
    for i, (name, content) in enumerate(entries, 1):
        story.append(Paragraph(f"{i}. {name}", heading_style))
        # Split very long lines so they remain inside the printable page width.
        wrapped = []
        for line in content.splitlines() or [""]:
            if len(line) <= 105:
                wrapped.append(line)
            else:
                wrapped.extend(line[k:k + 105] for k in range(0, len(line), 105))
        if not wrapped:
            wrapped = ["[empty file]"]
        story.append(Preformatted("\n".join(wrapped), code_style, maxLineLength=105))
        story.append(Spacer(1, 3 * mm))

    def footer(canvas, doc):
        canvas.saveState()
        canvas.setFont("Helvetica", 7)
        canvas.setFillColor(colors.grey)
        canvas.drawString(16 * mm, 10 * mm, "SINTU source snapshot — verify feature status separately")
        canvas.drawRightString(A4[0] - 16 * mm, 10 * mm, f"Page {doc.page}")
        canvas.restoreState()

    doc = SimpleDocTemplate(
        str(output), pagesize=A4, rightMargin=16 * mm, leftMargin=16 * mm,
        topMargin=15 * mm, bottomMargin=17 * mm, title="SINTU Repository Source Codebook",
        author="SINTU AI YOUTUBE STUDIO",
    )
    doc.build(story, onFirstPage=footer, onLaterPages=footer)
    digest = hashlib.sha256(output.read_bytes()).hexdigest()
    print(f"PDF: {output}")
    print(f"Included text files: {len(entries)}")
    print(f"Excluded/unsupported files: {len(omitted)}")
    print(f"Size: {output.stat().st_size} bytes")
    print(f"SHA256: {digest}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
