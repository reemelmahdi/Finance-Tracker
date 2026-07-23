"""Central configuration for the Finance Tracker."""
from __future__ import annotations

import os
from pathlib import Path

# Load a local .env (if present) so ANTHROPIC_API_KEY and friends are available
# without exporting them by hand. Everything imports config, so this runs once
# and early. No-op if python-dotenv isn't installed or there's no .env file.
try:
    from dotenv import load_dotenv

    load_dotenv()
except ImportError:
    pass

# --- Paths ------------------------------------------------------------------
ROOT = Path(__file__).resolve().parent
DB_PATH = ROOT / "finance.db"
SAMPLE_DATA_DIR = ROOT / "SampleData"

# Gmail OAuth: you download credentials.json once from Google Cloud Console.
# token.json is created automatically after the first browser authorization
# and reused on later runs (holds the refresh token).
CREDENTIALS_PATH = ROOT / "credentials.json"
TOKEN_PATH = ROOT / "token.json"

# Read-only Gmail access is all we need.
GMAIL_SCOPES = ["https://www.googleapis.com/auth/gmail.readonly"]

# --- Claude -----------------------------------------------------------------
# Extraction and the chatbot both use the Claude API. Set ANTHROPIC_API_KEY in
# your environment (or a .env file) to enable them.
CLAUDE_MODEL = "claude-opus-4-8"

# --- Receipt classification -------------------------------------------------
# A fixed category set keeps the dashboard breakdown and the chatbot's SQL
# predictable. The extractor is instructed to pick exactly one of these.
CATEGORIES = [
    "Food & Dining",
    "Groceries",
    "Subscriptions",
    "Shopping",
    "Transport",
    "Travel",
    "Utilities",
    "Health",
    "Entertainment",
    "Other",
]

# --- Gmail search -----------------------------------------------------------
# Gmail search query used to surface receipt-like mail. Tune as you like.
RECEIPT_QUERY = (
    "("
    "receipt OR invoice OR \"order confirmation\" OR \"your order\" OR "
    "\"payment received\" OR \"payment confirmation\" OR subscription OR "
    "\"your receipt\" OR \"order #\""
    ") newer_than:1y"
)

# Max messages to pull per ingest run (keeps API usage and cost bounded).
MAX_MESSAGES = int(os.environ.get("FT_MAX_MESSAGES", "40"))
