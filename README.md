# 💸 Finance Tracker

A personal finance tracker that ingests **receipt-like emails and receipt
images**, extracts structured fields with Claude (vision + text), stores them in
a local SQLite database, and exposes a **spend dashboard** plus a
**natural-language "chat with your data"** assistant.

- **Connect to Gmail** via the official Gmail API using OAuth 2.0 (no passwords).
- **Extract** merchant, date, amount, currency, category, invoice number, and
  free-form details from email bodies *and* image/PDF attachments.
- **Store** everything in one portable `finance.db`.
- **Dashboard**: total spend, category breakdown, spend over time, and top
  merchants.
- **Chat**: ask *"How much did I spend on food last month?"* — the question is
  compiled to SQL, executed read-only, and answered in plain English.

---

## Screenshots

### Dashboard

Total spend, category breakdown, and spend over time:

![Dashboard overview](screenshots/analysis_dashboard.PNG)

Top merchants by spend:

![Top merchants](screenshots/top_marchants.PNG)

### Chat with your data

Ask a question in plain English; the answer, generated SQL, and result table are
all shown:

![Chatbot answering a question about the biggest merchant](screenshots/chatbot_answerToBiggestMerchant.PNG)

### All receipts

Every extracted receipt in one table:

![All receipts table](screenshots/all_receipts.PNG)

### Ingestion

Fetch and extract receipts from Gmail, or from the bundled sample images:

![Ingesting sample images](screenshots/ingest_samples.PNG)


![Ingesting from Gmail](screenshots/ingest_gmail.PNG)
Now the total number of receipts increased in the database, previously they were 8, now its 10 after reading 3 emails, finding 2 with receipts, skipping 1 that was classified as irrelevant.

---

## Architecture & data flow

```
                 ┌─────────────────────────────────────────────┐
  Gmail API ─────►                                             │
  (OAuth2)       │  extractor.py                                │
                 │    Claude (claude-opus-4-8)                  │
  Image files ──►│    vision / text / PDF  ──►  Receipt (Pydantic)
  (SampleData/)  │    via messages.parse(output_format=...)     │
                 └───────────────────────┬─────────────────────┘
                                         │  validated record
                                         ▼
                              db.py  ──►  finance.db (SQLite)
                                         │
                        ┌────────────────┴────────────────┐
                        ▼                                  ▼
                app.py (Streamlit)                   chatbot.py
              dashboard + charts               NL → SQL → answer
```

| File | Responsibility |
|------|----------------|
| `config.py` | Paths, model id, category set, Gmail search query, limits |
| `gmail_client.py` | OAuth 2.0 desktop flow; MIME-tree walk to pull bodies + attachments |
| `extractor.py` | Claude extraction (vision/text/PDF) → validated `Receipt` model |
| `db.py` | SQLite schema, idempotent inserts, read-only query guard |
| `ingest.py` | Orchestration: fetch → extract → store (Gmail or local images) |
| `chatbot.py` | Text-to-SQL: NL question → SQL → execute → NL answer |
| `app.py` | Streamlit UI (dashboard tabs + chat) |

---

## How image & document parsing works

Traditional receipt parsers chain an OCR engine (Tesseract) with a thicket of
per-merchant regexes. That is brittle: every new store layout, currency symbol,
or photo angle breaks it. This project instead treats extraction as a
**vision-language model task with a constrained output schema**.

### 1. Multimodal input, one code path

`extractor.py` builds a Claude message whose content block is chosen by source
type, then calls the *same* parsing function for all of them:

- **Image** (`extract_from_image`) — the raw bytes are base64-encoded and sent
  as an `image` content block with the correct `media_type` (`image/png`,
  `image/jpeg`, …). Claude reads the receipt directly from the pixels — no
  separate OCR step, so it handles skew, logos, dot-matrix fonts, and mixed
  layouts that wreck classic OCR. This is what parses the `SampleData/` photos.
- **PDF** (`extract_from_pdf`) — sent as a base64 `document` block
  (`application/pdf`); Claude reads native text and embedded images.
- **Plain text / HTML email** (`extract_from_text`) — the email body (HTML
  stripped to text in `gmail_client._strip_html`) is passed as a `text` block.

Attachments are preferred over the email body when present, because a scanned
receipt is usually richer than the surrounding "your order shipped" boilerplate
(`ingest._pick_attachment`: PDF first, then image).

### 2. Schema-constrained output (no regex, no JSON-parsing guesswork)

Extraction uses Claude's **structured outputs** via the SDK helper
`client.messages.parse(..., output_format=Receipt)`. `Receipt` is a Pydantic
model (`extractor.py`); the SDK compiles it to a JSON Schema, constrains the
model's generation to that schema, and returns a **validated Python object** —
so downstream code never touches raw strings or `json.loads`.

The schema carries the extraction rules as field descriptions, which the model
follows during generation. Key fields:

- `is_receipt: bool` — a **relevance gate**. Marketing mail, shipping notices,
  and newsletters come back with `is_receipt=False` and are dropped by the
  ingest pipeline (`ingest.py` counts these as `not_receipt`). This is how the
  Gmail search's false positives get filtered without hand-written rules.
- `amount` — described as *"the grand total actually charged, not the subtotal,
  not per-line prices"*, which is why the Burrito Bar sample resolves to the
  `$22.11` balance due rather than the `$20.96` subtotal.
- `category` — constrained to the fixed set in `config.CATEGORIES`, so the
  dashboard breakdown and the chatbot's `WHERE category = ...` clauses stay
  predictable.
- `date` — normalized to ISO `YYYY-MM-DD` regardless of the receipt's own format.
- `currency` — ISO code (`USD`, `GBP`, `INR`, `UGX`, …), inferred from symbols
  and locale cues on the receipt.
- `invoice_number`, `additional_info` — reference id, and a one-line catch-all
  for anything else useful.

The validated `Receipt` is mapped to a DB row by `receipt_to_record`.

### Model

Everything uses `claude-opus-4-8` (`config.CLAUDE_MODEL`), which has native
high-resolution vision and structured-output support. Extraction runs at
`max_tokens=1024` (a receipt is small).

---

## How the chatbot works (text-to-SQL)

Structured financial data is a SQL problem, so the assistant is a **text-to-SQL
pipeline**, not a vector/RAG search. `chatbot.ask(question)` runs three steps:

1. **NL → SQL** (`question_to_sql`). Claude is given the table schema
   (`SCHEMA_DOC`), today's date (for relative ranges like "last month"), and the
   question. It returns a single query via structured output (a `SqlQuery`
   Pydantic model with one `sql` field), so the response is clean SQL, never
   prose or markdown fences.
2. **Guarded execution** (`db.run_select`). Before running, the SQL is validated:
   it must start with `SELECT`/`WITH`, and statements containing `;`, `INSERT`,
   `UPDATE`, `DELETE`, `DROP`, `ALTER`, `CREATE`, `ATTACH`, or `PRAGMA` are
   rejected. This blocks stacked-query and mutation attempts — the chatbot has
   **read-only** access to your data by construction.
3. **Rows → NL** (`answer_from_rows`). The executed result set is passed back to
   Claude, which writes a one- or two-sentence answer grounded in the actual
   numbers (with currency).

The UI (`app.py` → Ask tab) also shows the generated SQL and the raw result
table in an expander, so every answer is auditable.

**Example** — *"How much did I spend on food, by currency?"* compiles to:

```sql
SELECT currency, SUM(amount) AS total_spent
FROM receipts
WHERE category = 'Food & Dining'
GROUP BY currency
```

→ *"You spent a total of 120.00 INR and 47.36 USD on food."*

> **Multi-currency caveat:** the SQL correctly groups by `currency`, but the
> natural-language summary can occasionally prepend the wrong symbol when a
> query mixes currencies. Numbers and grouping are always correct; treat the
> ISO code in the result table as authoritative.

---

## Storage & schema

SQLite is used over CSV/JSON because both consumers are SQL-shaped: the
dashboard is `GROUP BY` aggregation and the chatbot is text-to-SQL. It needs no
server, is a single portable file, and the same schema moves to Postgres
unchanged if this ever goes multi-user.

```sql
CREATE TABLE receipts (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    source_type     TEXT NOT NULL,      -- 'email' | 'image' | 'pdf'
    source_id       TEXT UNIQUE,        -- gmail message id or 'file:<name>'  (dedupe key)
    merchant        TEXT,
    txn_date        TEXT,               -- ISO 'YYYY-MM-DD'
    amount          REAL,
    currency        TEXT,
    category        TEXT,
    invoice_number  TEXT,
    additional_info TEXT,
    raw_excerpt     TEXT,               -- short source snippet, for auditing
    ingested_at     TEXT
);
```

### Idempotent ingestion (dedupe)

`source_id` is `UNIQUE`. For Gmail it's the immutable message id; for local
files it's `file:<filename>`. `ingest.py` checks `already_ingested()` and
`insert_receipt()` catches the `IntegrityError`, so **re-running ingest never
creates duplicates** — that's why a second `python ingest.py samples` reports
`stored: 0, skipped: 9`.

---

## Gmail connection (OAuth 2.0, not passwords)

Google disabled password/IMAP-style logins for the Gmail API, so this uses the
supported **OAuth 2.0 desktop flow** (`gmail_client.get_service`):

1. First run: `credentials.json` (a Google Cloud "Desktop app" OAuth client)
   drives a browser consent screen (`InstalledAppFlow.run_local_server`).
2. The resulting credentials — including a **refresh token** — are cached to
   `token.json`; later runs refresh silently. Your password is never entered
   into or handled by this app.
3. Scope is `gmail.readonly` — the app can read mail, nothing else.

The one-time browser consent screen looks like this:

![Gmail OAuth authorization](screenshots/gmail_authentication.PNG)

Candidate mail is found with a Gmail search query (`config.RECEIPT_QUERY`:
`receipt OR invoice OR "order confirmation" OR ...`), then each message's MIME
tree is walked (`_walk_parts`) to collect the text body and any
image/PDF attachments. The `is_receipt` gate in extraction removes whatever the
search over-matches.

---

## Setup

### 1. Install

```bash
pip install -r requirements.txt
```

### 2. Anthropic API key (extraction + chat)

```bash
export ANTHROPIC_API_KEY=sk-ant-...          # macOS/Linux
$env:ANTHROPIC_API_KEY = "sk-ant-..."        # Windows PowerShell
```

Or copy `.env.example` to `.env`.

---

## Usage

```bash
# Try immediately with the bundled receipt images (no Gmail needed)
python ingest.py samples

# Ingest from Gmail (opens a browser once to authorize)
python ingest.py gmail

# Dashboard + chat (ingest buttons also live in the sidebar)
streamlit run app.py

# One-off question from the terminal
python chatbot.py "How much did I spend on food?"
```

To force a fresh re-extraction, delete `finance.db` and re-ingest.

---

## Security notes

- Gmail scope is read-only; the app cannot send or modify mail.
- The chatbot executes only validated `SELECT` statements — writes and DDL are
  rejected before hitting the database.
- Extraction sends receipt content (image bytes / email text) to the Anthropic
  API; nothing is sent anywhere else.

This is to test PR.
