"""Receipt extraction powered by the Claude API.

A single Claude call turns a receipt — whether it arrives as email text, an
image attachment (photo/scan), or a PDF invoice — into a validated, structured
record. We use `messages.parse` with a Pydantic schema so the response is
guaranteed to match our fields (no brittle regex per merchant).
"""
from __future__ import annotations

import base64
from typing import Optional

import anthropic
from pydantic import BaseModel, Field

from config import CATEGORIES, CLAUDE_MODEL


class Receipt(BaseModel):
    """Structured fields extracted from one receipt."""

    is_receipt: bool = Field(
        description="True only if this content is genuinely a purchase receipt, "
        "order confirmation, invoice, or subscription charge. False for "
        "marketing, newsletters, shipping-only notices, or anything without a "
        "monetary total."
    )
    merchant: Optional[str] = Field(
        default=None, description="The seller/store/service name."
    )
    date: Optional[str] = Field(
        default=None,
        description="Transaction date as ISO 'YYYY-MM-DD'. Null if not present.",
    )
    amount: Optional[float] = Field(
        default=None,
        description="The grand total actually charged, as a number (e.g. 25.25). "
        "Not the subtotal, not per-line prices.",
    )
    currency: Optional[str] = Field(
        default=None, description="ISO currency code, e.g. 'USD', 'EUR', 'GBP'."
    )
    category: Optional[str] = Field(
        default=None,
        description="Exactly one of: " + ", ".join(CATEGORIES) + ".",
    )
    invoice_number: Optional[str] = Field(
        default=None, description="Order/invoice/transaction number if shown."
    )
    additional_info: Optional[str] = Field(
        default=None,
        description="Any other useful detail in one short line: line items, "
        "payment method, billing period, tax, etc.",
    )


_SYSTEM = (
    "You extract structured data from purchase receipts. Read the provided "
    "receipt (text, image, or PDF) and fill in the schema. Report the total "
    "actually charged. Choose the single best-fitting category from the allowed "
    "list. If the content is not actually a receipt/invoice/order, set "
    "is_receipt to false and leave the other fields null."
)


def _client() -> anthropic.Anthropic:
    # Reads ANTHROPIC_API_KEY (or an `ant auth login` profile) from the env.
    return anthropic.Anthropic()


def _parse(content_blocks: list) -> Receipt:
    resp = _client().messages.parse(
        model=CLAUDE_MODEL,
        max_tokens=1024,
        system=_SYSTEM,
        messages=[{"role": "user", "content": content_blocks}],
        output_format=Receipt,
    )
    return resp.parsed_output


def extract_from_text(body: str) -> Receipt:
    """Extract from an email/plain-text receipt body."""
    return _parse([
        {"type": "text", "text": "Extract the receipt details:\n\n" + body[:12000]}
    ])


_IMAGE_MEDIA = {
    "png": "image/png",
    "jpg": "image/jpeg",
    "jpeg": "image/jpeg",
    "jfif": "image/jpeg",
    "gif": "image/gif",
    "webp": "image/webp",
}


def extract_from_image(data: bytes, ext: str) -> Receipt:
    """Extract from a receipt image (photo/scan). `ext` is the file extension."""
    media_type = _IMAGE_MEDIA.get(ext.lower().lstrip("."), "image/jpeg")
    b64 = base64.standard_b64encode(data).decode("utf-8")
    return _parse([
        {
            "type": "image",
            "source": {"type": "base64", "media_type": media_type, "data": b64},
        },
        {"type": "text", "text": "Extract the receipt details from this image."},
    ])


def extract_from_pdf(data: bytes) -> Receipt:
    """Extract from a PDF invoice/receipt."""
    b64 = base64.standard_b64encode(data).decode("utf-8")
    return _parse([
        {
            "type": "document",
            "source": {
                "type": "base64",
                "media_type": "application/pdf",
                "data": b64,
            },
        },
        {"type": "text", "text": "Extract the receipt details from this document."},
    ])


def receipt_to_record(receipt: Receipt, *, source_type: str, source_id: str,
                       raw_excerpt: str = "") -> dict:
    """Map a validated Receipt to a db.insert_receipt() record dict."""
    return {
        "source_type": source_type,
        "source_id": source_id,
        "merchant": receipt.merchant,
        "txn_date": receipt.date,
        "amount": receipt.amount,
        "currency": receipt.currency,
        "category": receipt.category,
        "invoice_number": receipt.invoice_number,
        "additional_info": receipt.additional_info,
        "raw_excerpt": raw_excerpt[:500],
    }
