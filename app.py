"""Finance Tracker — Streamlit dashboard + chat.

Run:  streamlit run app.py

Tabs:
  * Overview       — total spend, category breakdown, spend over time.
  * Ask            — natural-language "chat with your data".
  * Transactions   — the raw extracted receipts.

Ingest from the sidebar (Gmail, or the local SampleData images).
"""
from __future__ import annotations

import os

import pandas as pd
import plotly.express as px
import streamlit as st

import config  # noqa: F401 -- import for side effect: loads .env early
from db import init_db, load_receipts

# A small, colour-blind-friendly categorical palette (consistent across charts).
PALETTE = ["#3b82f6", "#f59e0b", "#10b981", "#ef4444", "#8b5cf6",
           "#ec4899", "#14b8a6", "#f97316", "#64748b", "#84cc16"]

st.set_page_config(page_title="Finance Tracker", page_icon="💸", layout="wide")
init_db()


# --------------------------------------------------------------------------- #
# Sidebar: ingestion
# --------------------------------------------------------------------------- #
def sidebar():
    st.sidebar.title("💸 Finance Tracker")
    st.sidebar.caption("Receipts from Gmail & images → SQLite → dashboard + chat")

    has_key = bool(os.environ.get("ANTHROPIC_API_KEY"))
    if not has_key:
        st.sidebar.warning(
            "Set ANTHROPIC_API_KEY to enable extraction and chat.", icon="🔑"
        )

    st.sidebar.subheader("Ingest receipts")

    if st.sidebar.button("📧 Fetch from Gmail", width="stretch",
                         disabled=not has_key):
        _run_ingest("gmail")

    if st.sidebar.button("🖼️ Ingest sample images", width="stretch",
                         disabled=not has_key):
        _run_ingest("samples")

    df = load_receipts()
    st.sidebar.metric("Receipts stored", len(df))


def _run_ingest(which: str):
    from ingest import ingest_gmail, ingest_local_images

    log_area = st.sidebar.empty()
    lines: list[str] = []

    def progress(msg: str):
        lines.append(msg)
        log_area.code("\n".join(lines[-12:]))

    with st.spinner(f"Ingesting from {which}..."):
        try:
            if which == "gmail":
                summary = ingest_gmail(progress=progress)
            else:
                summary = ingest_local_images(progress=progress)
            st.sidebar.success(f"Stored {summary['stored']} new receipt(s).")
        except Exception as e:
            st.sidebar.error(f"Ingest failed: {e}")


# --------------------------------------------------------------------------- #
# Tabs
# --------------------------------------------------------------------------- #
def overview_tab(df: pd.DataFrame):
    st.subheader("Overview")
    valid = df.dropna(subset=["amount"])
    total = valid["amount"].sum()
    currency = (valid["currency"].dropna().mode().iloc[0]
                if not valid["currency"].dropna().empty else "")

    c1, c2, c3 = st.columns(3)
    c1.metric("Total spend", f"{total:,.2f} {currency}")
    c2.metric("Receipts", len(df))
    c3.metric("Merchants", df["merchant"].nunique())

    left, right = st.columns(2)

    with left:
        st.markdown("**Spend by category**")
        by_cat = (valid.groupby("category", dropna=True)["amount"]
                  .sum().sort_values(ascending=False).reset_index())
        if by_cat.empty:
            st.info("No categorized spend yet.")
        else:
            fig = px.pie(by_cat, names="category", values="amount", hole=0.5,
                         color_discrete_sequence=PALETTE)
            fig.update_traces(textposition="inside", textinfo="percent+label")
            fig.update_layout(showlegend=False, margin=dict(t=10, b=10, l=10, r=10))
            st.plotly_chart(fig, width="stretch")

    with right:
        st.markdown("**Spend over time**")
        ts = valid.dropna(subset=["txn_date"]).copy()
        if ts.empty:
            st.info("No dated receipts yet.")
        else:
            ts["month"] = ts["txn_date"].dt.to_period("M").dt.to_timestamp()
            monthly = ts.groupby("month")["amount"].sum().reset_index()
            fig = px.bar(monthly, x="month", y="amount",
                         color_discrete_sequence=PALETTE)
            fig.update_layout(margin=dict(t=10, b=10, l=10, r=10),
                              xaxis_title="", yaxis_title="")
            st.plotly_chart(fig, width="stretch")

    st.markdown("**Top merchants**")
    top = (valid.groupby("merchant")["amount"].sum()
           .sort_values(ascending=False).head(10).reset_index())
    if not top.empty:
        fig = px.bar(top, x="amount", y="merchant", orientation="h",
                     color_discrete_sequence=PALETTE)
        fig.update_layout(margin=dict(t=10, b=10, l=10, r=10),
                          xaxis_title="", yaxis_title="",
                          yaxis=dict(autorange="reversed"))
        st.plotly_chart(fig, width="stretch")


def chat_tab():
    st.subheader("Ask about your spending")
    st.caption('e.g. "How much did I spend on food last month?", '
               '"What are my biggest merchants?", "Total spent on transport?"')

    if "chat" not in st.session_state:
        st.session_state.chat = []

    for msg in st.session_state.chat:
        with st.chat_message(msg["role"]):
            st.markdown(msg["content"])
            if msg.get("sql"):
                with st.expander("SQL used"):
                    st.code(msg["sql"], language="sql")
                if msg.get("rows") is not None and not msg["rows"].empty:
                    st.dataframe(msg["rows"], width="stretch", hide_index=True)

    if prompt := st.chat_input("Ask a question about your spending"):
        st.session_state.chat.append({"role": "user", "content": prompt})
        with st.chat_message("user"):
            st.markdown(prompt)
        with st.chat_message("assistant"):
            with st.spinner("Querying your data..."):
                from chatbot import ask
                try:
                    result = ask(prompt)
                except Exception as e:
                    result = {"answer": f"Something went wrong: {e}",
                              "sql": "", "rows": pd.DataFrame()}
            st.markdown(result["answer"])
            if result.get("sql"):
                with st.expander("SQL used"):
                    st.code(result["sql"], language="sql")
                if not result["rows"].empty:
                    st.dataframe(result["rows"], width="stretch",
                                 hide_index=True)
        st.session_state.chat.append({
            "role": "assistant", "content": result["answer"],
            "sql": result.get("sql"), "rows": result.get("rows"),
        })


def transactions_tab(df: pd.DataFrame):
    st.subheader("All receipts")
    if df.empty:
        st.info("No receipts yet — ingest some from the sidebar.")
        return
    show = df.copy()
    show["txn_date"] = pd.to_datetime(show["txn_date"], errors="coerce").dt.date
    cols = ["txn_date", "merchant", "amount", "currency", "category",
            "invoice_number", "source_type", "additional_info"]
    st.dataframe(show[cols], width="stretch", hide_index=True)


# --------------------------------------------------------------------------- #
def main():
    sidebar()
    df = load_receipts()

    tab1, tab2, tab3 = st.tabs(["📊 Overview", "💬 Ask", "🧾 Transactions"])
    with tab1:
        if df.empty:
            st.info("No receipts yet. Use the sidebar to ingest from Gmail or the "
                    "sample images.")
        else:
            overview_tab(df)
    with tab2:
        chat_tab()
    with tab3:
        transactions_tab(df)


if __name__ == "__main__":
    main()
