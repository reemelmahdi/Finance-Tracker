"""Ingestion pipeline: fetch sources -> extract with Claude -> store in SQLite.

Two entry points:
  * ingest_gmail()        — connect to Gmail and process receipt-like mail.
  * ingest_local_images() — process the receipt images in SampleData/ (handy for
                            trying the app before wiring up Gmail).

Both are safe to re-run: each source has a unique id and duplicates are skipped.
"""
from __future__ import annotations

from pathlib import Path
from typing import Callable, Optional

from config import MAX_MESSAGES, RECEIPT_QUERY, SAMPLE_DATA_DIR
from db import already_ingested, init_db, insert_receipt
from extractor import (extract_from_image, extract_from_pdf, extract_from_text,
                       receipt_to_record)

# Progress callback: fn(message: str) -> None. Defaults to print.
Progress = Optional[Callable[[str], None]]


def _log(cb: Progress, msg: str) -> None:
    (cb or print)(msg)


def ingest_gmail(progress: Progress = None, max_messages: int = MAX_MESSAGES) -> dict:
    """Fetch receipt-like Gmail messages, extract, and store. Returns a summary."""
    from gmail_client import fetch_email, get_service, search_messages

    init_db()
    service = get_service()
    _log(progress, "Searching Gmail for receipt-like messages...")
    ids = search_messages(service, RECEIPT_QUERY, max_messages)
    _log(progress, f"Found {len(ids)} candidate message(s).")

    stored = skipped = not_receipt = 0
    for i, mid in enumerate(ids, 1):
        if already_ingested(mid):
            skipped += 1
            continue
        try:
            email = fetch_email(service, mid)
        except Exception as e:  # keep going on a single bad message
            _log(progress, f"  [{i}/{len(ids)}] fetch failed: {e}")
            continue

        _log(progress, f"  [{i}/{len(ids)}] {email.subject[:60]!r}")

        # Prefer an image/PDF attachment (a real receipt scan) over the body.
        receipt = None
        source_type = "email"
        try:
            att = _pick_attachment(email.attachments)
            if att is not None:
                if att.mime_type == "application/pdf":
                    receipt, source_type = extract_from_pdf(att.data), "pdf"
                else:
                    ext = Path(att.filename).suffix or ".jpg"
                    receipt, source_type = extract_from_image(att.data, ext), "image"
            elif email.body_text:
                receipt = extract_from_text(
                    f"Subject: {email.subject}\nFrom: {email.sender}\n\n{email.body_text}"
                )
        except Exception as e:
            _log(progress, f"      extraction failed: {e}")
            continue

        if receipt is None or not receipt.is_receipt:
            not_receipt += 1
            continue

        record = receipt_to_record(
            receipt, source_type=source_type, source_id=mid,
            raw_excerpt=email.subject or email.body_text,
        )
        if insert_receipt(record):
            stored += 1
            _log(progress, f"      stored: {receipt.merchant} "
                           f"{receipt.amount} {receipt.currency}")
        else:
            skipped += 1

    summary = {"found": len(ids), "stored": stored,
               "skipped": skipped, "not_receipt": not_receipt}
    _log(progress, f"Done. {summary}")
    return summary


def _pick_attachment(attachments):
    """Choose the most receipt-like attachment (PDF or image), if any."""
    for att in attachments:
        if att.mime_type == "application/pdf":
            return att
    for att in attachments:
        if att.mime_type.startswith("image/"):
            return att
    return None


def ingest_local_images(progress: Progress = None,
                        directory: Path = SAMPLE_DATA_DIR) -> dict:
    """Extract receipts from image files in a local folder (e.g. SampleData/)."""
    init_db()
    image_exts = {".png", ".jpg", ".jpeg", ".jfif", ".gif", ".webp"}
    files = [p for p in sorted(directory.glob("*")) if p.suffix.lower() in image_exts]
    _log(progress, f"Found {len(files)} image(s) in {directory}.")

    stored = skipped = not_receipt = 0
    for i, path in enumerate(files, 1):
        source_id = f"file:{path.name}"
        if already_ingested(source_id):
            skipped += 1
            continue
        _log(progress, f"  [{i}/{len(files)}] {path.name}")
        try:
            receipt = extract_from_image(path.read_bytes(), path.suffix)
        except Exception as e:
            _log(progress, f"      extraction failed: {e}")
            continue

        if not receipt.is_receipt:
            not_receipt += 1
            continue

        record = receipt_to_record(
            receipt, source_type="image", source_id=source_id, raw_excerpt=path.name,
        )
        if insert_receipt(record):
            stored += 1
            _log(progress, f"      stored: {receipt.merchant} "
                           f"{receipt.amount} {receipt.currency}")
        else:
            skipped += 1

    summary = {"found": len(files), "stored": stored,
               "skipped": skipped, "not_receipt": not_receipt}
    _log(progress, f"Done. {summary}")
    return summary


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Ingest receipts into the tracker.")
    parser.add_argument("source", choices=["gmail", "samples"],
                        help="Where to ingest from.")
    args = parser.parse_args()

    if args.source == "gmail":
        ingest_gmail()
    else:
        ingest_local_images()
