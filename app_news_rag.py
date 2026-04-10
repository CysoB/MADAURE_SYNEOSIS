"""
Streamlit UI for the news RAG agent (Weaviate + Groq).

Features:
- On launch: automatic “this month” digest with map markers by country/region.
- Country filter + list of matching news; interactive Folium map.

Run from APP_NEWS:  streamlit run app_news_rag.py
"""

from __future__ import annotations

import os
from datetime import datetime

import folium
import streamlit as st
from dotenv import load_dotenv
from folium.plugins import MarkerCluster
from streamlit_folium import st_folium

from map_geography import (
    coords_for_country_field,
    item_matches_country_filter,
    sorted_unique_countries_from_items,
)

load_dotenv()

from rss_rag_agent import (
    WEAVIATE_INDEX_NAME,
    build_vector_store_from_documents,
    get_vector_store,
    get_weaviate_client,
    load_rss_documents,
    run_agent,
    split_documents,
)
from ai_guardrails import guard_user_question


def _monthly_digest_prompt() -> str:
    d = datetime.now()
    return (
        f"Today is {d.strftime('%Y-%m-%d')}. Using ONLY the retrieved context, list the most "
        f"important and distinct international news stories that appear relevant to the current "
        f"month ({d.strftime('%B %Y')}). For each story, set the country field to specific countries "
        f"or regions named in the text (comma-separated if needed)—not a generic 'International' "
        f"when places are named. Return as many distinct items as the context supports, up to 12."
    )


def _ensure_connection() -> bool:
    """Connect to Weaviate and store the vector store in session_state."""
    if st.session_state.get("vs") is not None and st.session_state.get("wv_client") is not None:
        return True
    try:
        client = get_weaviate_client()
        vs = get_vector_store(client)
        st.session_state.wv_client = client
        st.session_state.vs = vs
        st.session_state.pop("conn_error", None)
        return True
    except Exception as e:
        st.session_state.conn_error = str(e)
        st.session_state.wv_client = None
        st.session_state.vs = None
        return False


def _close_client_safe() -> None:
    c = st.session_state.get("wv_client")
    if c is not None:
        try:
            c.close()
        except Exception:
            pass
    st.session_state.wv_client = None
    st.session_state.vs = None


def _build_news_map(items: list) -> folium.Map:
    m = folium.Map(location=[22.0, 15.0], zoom_start=2, tiles="CartoDB positron")
    cluster = MarkerCluster(name="News").add_to(m)
    for idx, item in enumerate(items):
        pairs = coords_for_country_field(item.country)
        if not pairs:
            continue
        for label, (lat, lon) in pairs:
            short_title = (item.title or "")[:120]
            folium.Marker(
                location=[lat, lon],
                popup=folium.Popup(f"<b>{idx + 1}. {short_title}</b><br><i>{label}</i>", max_width=320),
                tooltip=(item.title or "")[:70] + ("…" if len(item.title or "") > 70 else ""),
            ).add_to(cluster)
    return m


def main() -> None:
    st.set_page_config(
        page_title="News RAG Agent",
        page_icon="📰",
        layout="wide",
    )

    st.title("News agent")


    if not os.getenv("GROQ_API_KEY"):
        st.warning(
            "**GROQ_API_KEY** is missing from the environment (e.g. `.env`). "
            "The agent cannot answer without it."
        )

    # Sidebar
    with st.sidebar:
        st.header("Settings")
        k = st.slider("Retrieved passages (k)", min_value=3, max_value=12, value=8)
        st.divider()
        st.subheader("Weaviate index")
        st.caption(f"Collection: `{WEAVIATE_INDEX_NAME}`")
        if st.button("Reconnect to Weaviate"):
            _close_client_safe()
            st.session_state.pop("monthly_digest_items", None)
            st.rerun()

        if st.button(
            "Reindex RSS feeds",
            help="Reload feeds, re-chunk, and rewrite the index (may take a while).",
        ):
            if not _ensure_connection():
                st.error(st.session_state.get("conn_error", "Connection failed."))
            else:
                with st.spinner("Loading feeds, splitting, indexing…"):
                    try:
                        docs = load_rss_documents()
                        chunks = split_documents(docs)
                        build_vector_store_from_documents(
                            st.session_state.wv_client,
                            chunks,
                            recreate=True,
                        )
                        st.session_state.vs = get_vector_store(st.session_state.wv_client)
                        st.session_state.pop("monthly_digest_items", None)
                    except Exception as e:
                        st.session_state.index_error = str(e)
                        st.error(str(e))
                    else:
                        st.session_state.index_ok = f"{len(docs)} documents → {len(chunks)} chunks indexed."
                        st.rerun()

        if st.button("Refresh monthly map digest", help="Re-run the agent for this month’s stories and update the map."):
            st.session_state.pop("monthly_digest_items", None)
            st.session_state.pop("monthly_digest_error", None)
            st.rerun()

        if st.session_state.get("index_ok"):
            st.success(st.session_state.index_ok)
            del st.session_state.index_ok
        if st.session_state.get("index_error"):
            st.error(st.session_state.index_error)
            del st.session_state.index_error

    # Connection
    if not _ensure_connection():
        st.error(
            "Cannot reach Weaviate. "
            f"Details: **{st.session_state.get('conn_error', 'unknown')}**\n\n"
            "Ensure Weaviate is running (e.g. local Docker) and set "
            "`WEAVIATE_HOST`, `WEAVIATE_HTTP_PORT`, `WEAVIATE_GRPC_PORT` if needed."
        )
        st.stop()

    # --- Auto-load this month’s digest (once per session until refresh) ---
    if os.getenv("GROQ_API_KEY") and "monthly_digest_items" not in st.session_state:
        with st.spinner("Loading this month’s news for the map…"):
            try:
                digest_k = max(k, 8)
                rep = run_agent(_monthly_digest_prompt(), st.session_state.vs, k=digest_k)
                st.session_state.monthly_digest_items = list(rep.items)
                st.session_state.pop("monthly_digest_error", None)
            except Exception as e:
                st.session_state.monthly_digest_items = []
                st.session_state.monthly_digest_error = str(e)

    monthly_items: list = st.session_state.get("monthly_digest_items") or []
    if st.session_state.get("monthly_digest_error"):
        st.error(f"Monthly digest failed: {st.session_state['monthly_digest_error']}")

    # --- Map + country filter ---
    st.subheader("This month · map & news")
    countries = ["All"] + sorted_unique_countries_from_items(monthly_items)
    c_map, c_list = st.columns([1.15, 1.0], gap="large")

    with c_map:
        if monthly_items and any(coords_for_country_field(it.country) for it in monthly_items):
            news_map = _build_news_map(monthly_items)
            st_folium(news_map, width=None, height=420, returned_objects=[], key="news_map")
        else:
            st.info(
                "No geocoded locations yet. Ensure stories include recognizable country names "
                "in the **country** field, or reindex feeds and refresh the digest."
            )

    with c_list:
        selected = st.selectbox(
            "Filter by location",
            options=countries,
            index=0,
            key="country_filter",
            help="Shows news whose primary location matches the selection.",
        )
        filtered = [it for it in monthly_items if item_matches_country_filter(it, selected)]
        if not monthly_items:
            st.caption("No digest items loaded.")
        elif not filtered:
            st.caption("No items for this filter.")
        for i, item in enumerate(filtered, start=1):
            with st.expander(f"**{i}. {item.title}**", expanded=i <= 5):
                st.markdown(item.summary)
                st.caption(f"Primary location: **{item.country}**")

    st.divider()

    # --- Free-form Q&A ---
    st.subheader("Ask your own question")
    examples = [
        "What are the main trends in recent headlines?",
        "Any stories about climate or the environment?",
        "Summarize relevant international news.",
    ]
    st.caption("Quick examples:")
    ec1, ec2, ec3 = st.columns(3)
    for i, (col, ex) in enumerate(zip((ec1, ec2, ec3), examples)):
        with col:
            label = ex[:52] + ("…" if len(ex) > 52 else "")
            if st.button(label, key=f"example_{i}", use_container_width=True):
                st.session_state.question_utilisateur = ex
                st.rerun()

    question = st.text_area(
        "Your question",
        height=100,
        placeholder="e.g. What is the latest on defense or geopolitics?",
        key="question_utilisateur",
    )

    col_a, _ = st.columns([1, 4])
    with col_a:
        submit = st.button("Ask the agent", type="primary", use_container_width=True)

    if submit:
        q = (question or "").strip()
        if not q:
            st.warning("Enter a question.")
        elif not os.getenv("GROQ_API_KEY"):
            st.error("Set **GROQ_API_KEY** in `.env`.")
        else:
            gr = guard_user_question(q)
            if not gr.allowed:
                st.error(gr.reason or "Requête refusée par sécurité.")
                st.stop()
            with st.spinner("Querying the index and generating a response…"):
                try:
                    rep = run_agent(gr.sanitized_input, st.session_state.vs, k=k)
                except Exception as e:
                    st.error(f"Agent error: {e}")
                else:
                    st.subheader("Response")
                    if not rep.items:
                        st.info(
                            "No news items returned for this query (empty context or retrieval too narrow)."
                        )
                    for i, item in enumerate(rep.items, start=1):
                        with st.expander(f"**{i}. {item.title}**", expanded=i <= 3):
                            st.markdown(item.summary)
                            st.caption(f"Primary location: **{item.country}**")


if __name__ == "__main__":
    main()
