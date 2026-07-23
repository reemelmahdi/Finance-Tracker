"""Chat with your spending data — text-to-SQL over the receipts table.

Flow per question:
  1. Claude turns the question into a single read-only SQLite SELECT
     (structured output, so we get clean SQL, not prose).
  2. We validate it's a SELECT and run it (db.run_select guards against writes).
  3. Claude turns the rows back into a short natural-language answer.

Structured financial data is exactly what SQL is good at, so no vector store is
needed — "How much did I spend on food last month?" becomes a GROUP BY.
"""
from __future__ import annotations

from datetime import date

import anthropic
import pandas as pd
from pydantic import BaseModel, Field

from config import CLAUDE_MODEL
from db import run_select

SCHEMA_DOC = """
Table: receipts
  merchant        TEXT     -- store/service name
  txn_date        TEXT     -- ISO 'YYYY-MM-DD'
  amount          REAL     -- total charged
  currency        TEXT     -- e.g. 'USD'
  category        TEXT     -- one of: Food & Dining, Groceries, Subscriptions,
                           --   Shopping, Transport, Travel, Utilities, Health,
                           --   Entertainment, Other
  invoice_number  TEXT
  additional_info TEXT
  source_type     TEXT     -- 'email' | 'image' | 'pdf'
This is SQLite. Use date() / strftime() for date math. 'Food' means the
'Food & Dining' category. Amounts are already totals.
""".strip()


class SqlQuery(BaseModel):
    sql: str = Field(description="A single read-only SQLite SELECT statement, no "
                                 "trailing semicolon, that answers the question.")


def _client() -> anthropic.Anthropic:
    return anthropic.Anthropic()


def question_to_sql(question: str) -> str:
    system = (
        "You translate questions about personal spending into SQLite SELECT "
        f"queries. Today's date is {date.today().isoformat()}.\n\n{SCHEMA_DOC}\n\n"
        "Return only a SELECT (or WITH ... SELECT). Never modify data."
    )
    resp = _client().messages.parse(
        model=CLAUDE_MODEL,
        max_tokens=512,
        system=system,
        messages=[{"role": "user", "content": question}],
        output_format=SqlQuery,
    )
    return resp.parsed_output.sql


def answer_from_rows(question: str, sql: str, rows: pd.DataFrame) -> str:
    table = rows.to_string(index=False) if not rows.empty else "(no rows)"
    prompt = (
        f"Question: {question}\n\n"
        f"SQL run:\n{sql}\n\n"
        f"Result:\n{table}\n\n"
        "Answer the question in one or two sentences, using the numbers above. "
        "Include the currency. If there are no rows, say no matching data was found."
    )
    resp = _client().messages.create(
        model=CLAUDE_MODEL,
        max_tokens=400,
        messages=[{"role": "user", "content": prompt}],
    )
    return "".join(b.text for b in resp.content if b.type == "text").strip()


def ask(question: str) -> dict:
    """Answer a spending question. Returns {answer, sql, rows}."""
    sql = question_to_sql(question)
    try:
        rows = run_select(sql)
    except Exception as e:
        return {"answer": f"I generated a query I couldn't safely run: {e}",
                "sql": sql, "rows": pd.DataFrame()}
    answer = answer_from_rows(question, sql, rows)
    return {"answer": answer, "sql": sql, "rows": rows}


if __name__ == "__main__":
    import sys
    q = " ".join(sys.argv[1:]) or "How much did I spend in total?"
    result = ask(q)
    print("SQL:", result["sql"])
    print("Answer:", result["answer"])
