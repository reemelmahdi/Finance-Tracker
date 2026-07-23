"""Gmail connection via the official Gmail API using OAuth 2.0.

Why not email + password? Google disabled password/IMAP-style logins for the
API years ago. The supported path is OAuth: you register an app once in Google
Cloud, download `credentials.json`, and the first run opens a browser for you to
grant read-only access. A refresh token is cached in `token.json` so later runs
are silent — no password is ever handled by this app.

Setup (one time):
  1. https://console.cloud.google.com  ->  create a project.
  2. Enable the "Gmail API".
  3. Configure the OAuth consent screen (External, add yourself as a test user).
  4. Create an OAuth client ID of type "Desktop app"; download it as
     `credentials.json` into this folder.
"""
from __future__ import annotations

import base64
from dataclasses import dataclass, field
from typing import Optional

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build

from config import CREDENTIALS_PATH, GMAIL_SCOPES, TOKEN_PATH


@dataclass
class Attachment:
    filename: str
    mime_type: str
    data: bytes


@dataclass
class FetchedEmail:
    message_id: str
    subject: str
    sender: str
    date: str
    body_text: str
    attachments: list[Attachment] = field(default_factory=list)


def get_service():
    """Return an authorized Gmail API service, running the OAuth flow if needed."""
    creds: Optional[Credentials] = None
    if TOKEN_PATH.exists():
        creds = Credentials.from_authorized_user_file(str(TOKEN_PATH), GMAIL_SCOPES)

    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request())
        else:
            if not CREDENTIALS_PATH.exists():
                raise FileNotFoundError(
                    f"Missing {CREDENTIALS_PATH.name}. Download an OAuth 'Desktop "
                    "app' client from Google Cloud Console (see gmail_client.py "
                    "docstring) and place it here."
                )
            flow = InstalledAppFlow.from_client_secrets_file(
                str(CREDENTIALS_PATH), GMAIL_SCOPES
            )
            creds = flow.run_local_server(port=0)
        TOKEN_PATH.write_text(creds.to_json())

    return build("gmail", "v1", credentials=creds)


def _walk_parts(parts: list, out_body: list[str], out_attachments: list[dict]):
    """Recursively collect text bodies and attachment part metadata."""
    for part in parts or []:
        mime = part.get("mimeType", "")
        body = part.get("body", {})
        filename = part.get("filename", "")

        if part.get("parts"):
            _walk_parts(part["parts"], out_body, out_attachments)

        if filename and body.get("attachmentId"):
            out_attachments.append({
                "filename": filename,
                "mime_type": mime,
                "attachment_id": body["attachmentId"],
            })
        elif mime == "text/plain" and body.get("data"):
            out_body.append(_decode(body["data"]))
        elif mime == "text/html" and body.get("data") and not out_body:
            # Fall back to HTML only if no plain text was found.
            out_body.append(_strip_html(_decode(body["data"])))


def _decode(data: str) -> str:
    return base64.urlsafe_b64decode(data.encode("utf-8")).decode("utf-8", "replace")


def _strip_html(html: str) -> str:
    import re
    text = re.sub(r"(?is)<(script|style).*?</\1>", " ", html)
    text = re.sub(r"(?s)<[^>]+>", " ", text)
    text = re.sub(r"&nbsp;", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def _header(headers: list[dict], name: str) -> str:
    for h in headers:
        if h.get("name", "").lower() == name.lower():
            return h.get("value", "")
    return ""


# Attachment types we can extract from.
_INGESTIBLE_MIME = (
    "image/png", "image/jpeg", "image/jpg", "image/gif", "image/webp",
    "application/pdf",
)


def search_messages(service, query: str, max_results: int) -> list[str]:
    """Return message IDs matching the Gmail search query."""
    ids: list[str] = []
    page_token = None
    while len(ids) < max_results:
        resp = (
            service.users()
            .messages()
            .list(userId="me", q=query, maxResults=min(100, max_results - len(ids)),
                  pageToken=page_token)
            .execute()
        )
        ids.extend(m["id"] for m in resp.get("messages", []))
        page_token = resp.get("nextPageToken")
        if not page_token:
            break
    return ids[:max_results]


def fetch_email(service, message_id: str, *, download_attachments: bool = True) -> FetchedEmail:
    msg = service.users().messages().get(userId="me", id=message_id, format="full").execute()
    payload = msg.get("payload", {})
    headers = payload.get("headers", [])

    body_parts: list[str] = []
    attachment_meta: list[dict] = []

    if payload.get("parts"):
        _walk_parts(payload["parts"], body_parts, attachment_meta)
    else:  # single-part message
        b = payload.get("body", {})
        if b.get("data"):
            text = _decode(b["data"])
            if payload.get("mimeType") == "text/html":
                text = _strip_html(text)
            body_parts.append(text)

    attachments: list[Attachment] = []
    if download_attachments:
        for meta in attachment_meta:
            if meta["mime_type"] not in _INGESTIBLE_MIME:
                continue
            att = (
                service.users().messages().attachments()
                .get(userId="me", messageId=message_id, id=meta["attachment_id"])
                .execute()
            )
            data = base64.urlsafe_b64decode(att["data"].encode("utf-8"))
            attachments.append(Attachment(meta["filename"], meta["mime_type"], data))

    return FetchedEmail(
        message_id=message_id,
        subject=_header(headers, "Subject"),
        sender=_header(headers, "From"),
        date=_header(headers, "Date"),
        body_text="\n".join(body_parts).strip(),
        attachments=attachments,
    )
