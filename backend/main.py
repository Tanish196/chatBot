"""
ChatBot backend -- FastAPI + LangChain + Ollama (phi4-mini)

Key fixes:
- Custom web_search tool using ddgs directly with structured results (title, URL, snippet),
  filtering placeholder hosts (example.com, etc.) and empty snippets.
- Custom wikipedia_search tool extracting structured wikitables (with numeric parsing and
  in-Python descending sort) for ranking queries, or plain-text extracts with source URLs.
- Robust parse_tool_invocation() supporting phi-4-mini raw tags (<|tool_call|>),
  JSON arrays/objects, and ReAct formats (ACTION: ... QUERY: ...).
- Repeated tool-call detection (returns TOOL_ALREADY_CALLED to break tool loops).
- Strict iteration limit (MAX_TOOL_ITERATIONS = 5) forcing final text answer.
- Diff-streaming in event_stream() with strip_json_and_tool_tags() ensuring raw tool JSON,
  model commands, or internal markers NEVER leak into user-facing chat chunks.
- Database message history sanitized to prevent old malformed JSON messages from
  contaminating the model context.
- Low temperature (0.1) and seed (42) for deterministic, grounded completions.
- Outbound HTTP timeout (REQUEST_TIMEOUT = 15s).
"""

import json
import logging
import os
import re
import sqlite3
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import Annotated, Any, Dict, Optional, Tuple, TypedDict, Union
from urllib.parse import urlparse

import requests as _requests
from bs4 import BeautifulSoup
from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from langchain_core.messages import (
    AIMessage,
    BaseMessage,
    HumanMessage,
    SystemMessage,
    ToolMessage,
)
from langchain_core.tools import tool
from langchain_ollama import ChatOllama
from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from pydantic import BaseModel

from mcp_client import mcp_manager

# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("chatbot")

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------
REQUEST_TIMEOUT = 15          # seconds for all outbound HTTP calls
MAX_TOOL_ITERATIONS = 5       # max agent tool-call rounds before forcing final answer
WIKI_USER_AGENT = "chatBot/1.0 (educational project; contact=local)"
PLACEHOLDER_HOSTS = {"example.com", "example.org", "example.net", "test.com"}


# ---------------------------------------------------------------------------
# Helpers: URL & Result Validation
# ---------------------------------------------------------------------------
def _is_placeholder_url(url: str) -> bool:
    """Return True if the URL belongs to a known placeholder or dummy host."""
    try:
        host = urlparse(url).netloc.lower().lstrip("www.")
        return host in PLACEHOLDER_HOSTS or not host
    except Exception:
        return True


def _format_search_results(results: list) -> str:
    """Render a list of {title, href, body} dicts as a numbered readable string."""
    if not results:
        return "NO_RESULTS"
    lines = []
    for i, r in enumerate(results, 1):
        title = r.get("title", "").strip()
        url = r.get("href", r.get("link", "")).strip()
        snippet = r.get("body", r.get("snippet", "")).strip()
        lines.append(f"[{i}] {title}\n    URL: {url}\n    Snippet: {snippet}")
    return "\n\n".join(lines)


def parse_gross_figure(gross_str: str) -> float:
    """Parse numeric gross figure in crores (or raw millions/billions).
    Returns float value for numerical sorting in Python."""
    clean = re.sub(r'\[.*?\]', '', gross_str)
    clean = clean.replace(',', '').replace('$', '').replace('₹', '').strip()
    
    m_crore = re.search(r'([\d\.]+)\s*(?:crore|cr)', clean, re.IGNORECASE)
    if m_crore:
        try:
            return float(m_crore.group(1))
        except ValueError:
            pass
            
    m_num = re.search(r'([\d\.]+)', clean)
    if m_num:
        try:
            return float(m_num.group(1))
        except ValueError:
            pass
    return 0.0


# ---------------------------------------------------------------------------
# Tool Parsing & Text Sanitization
# ---------------------------------------------------------------------------
def parse_tool_invocation(text: str) -> tuple[Optional[str], Union[dict, str, None]]:
    """Extract tool name and query/arguments from various model response formats:
    - <|tool_call|> tags (phi4-mini)
    - Raw JSON arrays or objects
    - Markdown code blocks
    - ReAct formats: ACTION: tool(arg="...") or ACTION: tool \n (ARGS|PATH|QUERY|INPUT): ...
    - Standard function calls
    """
    if not text:
        return None, None
    text = text.strip()

    # 1. <|tool_call|> format (phi4-mini Ollama raw tag)
    if '<|tool_call|>' in text:
        content = text.split('<|tool_call|>')[-1].split('<|/tool_call|>')[0].strip()
        try:
            data = json.loads(content)
            if isinstance(data, list) and data:
                data = data[0]
            if isinstance(data, dict):
                name = data.get('name') or data.get('function', {}).get('name')
                args = data.get('arguments') or data.get('parameters') or {}
                if isinstance(args, str):
                    try:
                        args = json.loads(args)
                    except Exception:
                        pass
                if isinstance(args, dict) and 'query' in args and len(args) == 1:
                    args = args['query']
                if name:
                    return str(name).strip().lower(), args
        except Exception:
            pass
        name_m = re.search(r'"name"\s*:\s*"([^"]+)"', content)
        query_m = re.search(r'"query"\s*:\s*"([^"]+)"', content)
        if name_m and query_m:
            return name_m.group(1).strip().lower(), query_m.group(1).strip()
        if name_m:
            return name_m.group(1).strip().lower(), {}

    # 2. Raw JSON or markdown fenced JSON
    json_candidates = []
    if '```' in text:
        blocks = re.findall(r'```(?:json)?\s*([\s\S]*?)```', text)
        json_candidates.extend(blocks)
    json_candidates.append(text)
    for cand in json_candidates:
        cand = cand.strip()
        if (cand.startswith('{') and cand.endswith('}')) or (cand.startswith('[') and cand.endswith(']')):
            try:
                data = json.loads(cand)
                if isinstance(data, list) and data:
                    data = data[0]
                if isinstance(data, dict):
                    name = data.get('name') or data.get('tool') or data.get('function', {}).get('name')
                    args = data.get('arguments') or data.get('parameters') or data.get('args') or {}
                    if isinstance(args, str):
                        try:
                            args = json.loads(args)
                        except Exception:
                            pass
                    if isinstance(args, dict) and 'query' in args and len(args) == 1:
                        args = args['query']
                    if name:
                        return str(name).strip().lower(), args
            except Exception:
                pass

    # 3. ACTION: tool_name(args) or known_tool(args)
    m_call = re.search(
        r'ACTION:\s*([a-zA-Z0-9_]+)\s*\(([\s\S]*?)\)',
        text,
        re.IGNORECASE,
    )
    if not m_call:
        m_call = re.search(
            r'\b(web_search|wikipedia_search|read_text_file|read_file|read_multiple_files|write_file|edit_file|list_directory|list_directory_with_sizes|directory_tree|search_files|get_file_info|move_file|create_directory|list_allowed_directories)\s*\(([\s\S]*?)\)',
            text,
            re.IGNORECASE,
        )
    if m_call:
        name = m_call.group(1).lower().strip()
        arg = m_call.group(2).strip()
        if arg:
            if arg.startswith('{') and arg.endswith('}'):
                try:
                    return name, json.loads(arg)
                except Exception:
                    pass
            kv = re.findall(r'([a-zA-Z0-9_]+)\s*[:=]\s*(?:"([^"]*)"|\'([^\']*)\'|([^\s,)]+))', arg)
            if kv:
                d = {}
                for item in kv:
                    k = item[0]
                    v = item[1] or item[2] or item[3]
                    d[k] = v
                if 'query' in d and len(d) == 1:
                    return name, d['query']
                return name, d
            return name, arg.strip('"\'')
        return name, {}

    # 4. ACTION: tool_name \n (ARGS|PATH|QUERY|INPUT): arg
    m_react = re.search(
        r'ACTION:\s*([a-zA-Z0-9_]+)[\r\n]+\s*(?:ARGS|PATH|QUERY|INPUT):\s*([\s\S]*)',
        text,
        re.IGNORECASE,
    )
    if m_react:
        name = m_react.group(1).strip().lower()
        val = m_react.group(2).strip().strip('"\'')
        if val.startswith('{') and val.endswith('}'):
            try:
                d = json.loads(val)
                if isinstance(d, dict) and 'query' in d and len(d) == 1:
                    return name, d['query']
                return name, d
            except Exception:
                pass
        return name, val

    # 5. ACTION: tool_name arg
    m_simple = re.search(
        r'^ACTION:\s*([a-zA-Z0-9_]+)\s*[:\-]?\s*(.*)$',
        text,
        re.IGNORECASE | re.MULTILINE,
    )
    if m_simple:
        name = m_simple.group(1).strip().lower()
        val = m_simple.group(2).strip().strip('"\'')
        return name, val

    return None, None


def strip_json_and_tool_tags(text: str) -> str:
    """Remove raw <|tool_call|> tags, tool call JSON blocks, and ACTION markers
    from assistant text before streaming to user or persisting in DB.
    """
    if not text:
        return ""
        
    # Strip <|tool_call|> ... <|/tool_call|>
    text = re.sub(r'<\|tool_call\|>[\s\S]*?<\|/tool_call\|>', '', text)

    # Strip balanced JSON following <|tool_call|> if closing tag is absent
    if '<|tool_call|>' in text:
        parts = text.split('<|tool_call|>')
        cleaned_parts = [parts[0]]
        for p in parts[1:]:
            p = p.strip()
            if p.startswith(('{', '[')):
                stack = []
                idx = 0
                for char in p:
                    idx += 1
                    if char in '{[':
                        stack.append(char)
                    elif char in '}]':
                        if stack:
                            stack.pop()
                        if not stack:
                            break
                cleaned_parts.append(p[idx:].strip())
            else:
                cleaned_parts.append(p)
        text = " ".join(cleaned_parts)

    # Strip markdown fenced json containing tool calls
    text = re.sub(r'```(?:json)?\s*\[?\s*\{[\s\S]*?"name"[\s\S]*?\}?\s*\]?\s*```', '', text)

    # Strip standalone JSON tool arrays: [{"name": ...}] or {"name": ...}
    if '[{"name"' in text or '{"name"' in text:
        text = re.sub(r'\[\s*\{\s*"name"[\s\S]*?\}\s*\]', '', text)
        text = re.sub(r'\{\s*"name"[\s\S]*?\}', '', text)

    # Strip ACTION: and ARGS/QUERY/PATH/INPUT lines
    text = re.sub(r'^ACTION:\s*[a-zA-Z0-9_]+.*$', '', text, flags=re.MULTILINE | re.IGNORECASE)
    text = re.sub(r'^(?:ARGS|QUERY|PATH|INPUT):\s*.*$', '', text, flags=re.MULTILINE | re.IGNORECASE)
    
    return text.lstrip()


# ---------------------------------------------------------------------------
# Tools
# ---------------------------------------------------------------------------
@tool
def web_search(query: str) -> str:
    """Search the web using DuckDuckGo and return structured results with titles,
    snippets, and source URLs. Use this for current events, news, box-office figures,
    rankings, and any information that may not be in Wikipedia.

    Args:
        query: The search query string.

    Returns:
        Numbered results with title, URL, and snippet, or an error message.
    """
    logger.info("[tool:web_search] query=%r", query)
    try:
        from ddgs import DDGS
        with DDGS() as ddgs:
            raw = list(ddgs.text(query, max_results=6))
    except Exception as exc:
        logger.error("[tool:web_search] DDGS error: %s", exc)
        return f"SEARCH_ERROR: {exc}"

    good = [
        r for r in raw
        if r.get("body", "").strip()
        and not _is_placeholder_url(r.get("href", ""))
    ]

    if not good:
        logger.warning("[tool:web_search] No usable results for query=%r", query)
        return "NO_RESULTS: The search returned no usable results. Do not invent information."

    result_str = _format_search_results(good)
    logger.info("[tool:web_search] Returning %d results", len(good))
    return result_str


@tool
def wikipedia_search(query: str) -> str:
    """Search Wikipedia for encyclopedic information about a topic.
    Returns structured ranking tables (with numerical sorting and gross figures)
    when available, or article text from Wikipedia with source URLs.

    Args:
        query: The topic or article title to look up.

    Returns:
        Structured ranking table or article text from Wikipedia with source URL, or error.
    """
    logger.info("[tool:wikipedia_search] query=%r", query)
    headers = {"User-Agent": WIKI_USER_AGENT}

    # Step 1: Search for matching page titles
    try:
        search_resp = _requests.get(
            "https://en.wikipedia.org/w/api.php",
            params={
                "action": "query",
                "list": "search",
                "srsearch": query,
                "srlimit": 3,
                "format": "json",
            },
            headers=headers,
            timeout=REQUEST_TIMEOUT,
        )
        search_resp.raise_for_status()
        search_data = search_resp.json()
        hits = search_data.get("query", {}).get("search", [])
    except Exception as exc:
        logger.error("[tool:wikipedia_search] Search error: %s", exc)
        return f"WIKIPEDIA_ERROR: {exc}"

    if not hits:
        return "NO_RESULTS: No Wikipedia article found for that query."

    page_title = hits[0]["title"]
    page_url = f"https://en.wikipedia.org/wiki/{page_title.replace(' ', '_')}"

    # Step 2: Extract structured wikitables (e.g. for ranking / gross lists)
    try:
        parse_resp = _requests.get(
            "https://en.wikipedia.org/w/api.php",
            params={
                "action": "parse",
                "page": page_title,
                "prop": "text",
                "format": "json",
            },
            headers=headers,
            timeout=REQUEST_TIMEOUT,
        )
        if parse_resp.status_code == 200:
            parse_data = parse_resp.json()
            html = parse_data.get("parse", {}).get("text", {}).get("*", "")
            if html:
                soup = BeautifulSoup(html, "html.parser")
                tables = soup.find_all("table", class_=lambda c: c and "wikitable" in c)
                
                extracted_tables = []
                for table in tables:
                    rows = table.find_all("tr")
                    if not rows:
                        continue
                    headers_row = [re.sub(r'\[.*?\]', '', h.get_text()).strip() for h in rows[0].find_all(["th", "td"])]
                    headers_lower = [h.lower() for h in headers_row]
                    
                    has_title = any(any(k in h for k in ["title", "film", "movie", "name"]) for h in headers_lower)
                    has_gross = any(any(k in h for k in ["gross", "collection", "earnings", "box office"]) for h in headers_lower)
                    
                    if not (has_title and has_gross):
                        continue
                        
                    records = []
                    for row in rows[1:]:
                        cells = row.find_all(["td", "th"])
                        if not cells:
                            continue
                        row_data = [re.sub(r'\[.*?\]', '', c.get_text()).strip().replace('\xa0', ' ') for c in cells]
                        
                        r_title = None
                        r_gross = None
                        r_year = None
                        
                        for idx, val in enumerate(row_data):
                            if idx < len(headers_row):
                                col = headers_row[idx].lower()
                                if not r_title and any(x in col for x in ["title", "film", "name"]):
                                    r_title = val
                                elif not r_gross and any(x in col for x in ["gross", "collection", "box office"]):
                                    r_gross = val
                                elif not r_year and "year" in col:
                                    r_year = val
                                    
                        if r_title and r_gross:
                            num = parse_gross_figure(r_gross)
                            if num > 0:
                                records.append({
                                    "title": r_title,
                                    "gross": r_gross,
                                    "numeric_gross": num,
                                    "year": r_year or "",
                                })
                                
                    if records:
                        records.sort(key=lambda x: x["numeric_gross"], reverse=True)
                        extracted_tables.append(records)

                if extracted_tables:
                    primary_table = extracted_tables[0]
                    lines = [f"Source: {page_url}", "Structured Ranking Table (Worldwide Gross):"]
                    for idx, r in enumerate(primary_table[:15], 1):
                        yr_str = f" ({r['year']})" if r['year'] else ""
                        lines.append(f"{idx}. {r['title']} - {r['gross']}{yr_str}")
                    result_table_str = "\n".join(lines)
                    logger.info("[tool:wikipedia_search] Returning %d structured records from page=%r", len(primary_table[:15]), page_title)
                    return result_table_str
    except Exception as exc:
        logger.warning("[tool:wikipedia_search] Table parse failed, falling back to extract: %s", exc)

    # Step 3: Plain-text extract fallback
    try:
        extract_resp = _requests.get(
            "https://en.wikipedia.org/w/api.php",
            params={
                "action": "query",
                "prop": "extracts",
                "exintro": False,
                "explaintext": True,
                "exsectionformat": "plain",
                "titles": page_title,
                "format": "json",
                "formatversion": "2",
                "exlimit": "1",
            },
            headers=headers,
            timeout=REQUEST_TIMEOUT,
        )
        extract_resp.raise_for_status()
        extract_data = extract_resp.json()
        pages = extract_data.get("query", {}).get("pages", [])
        if not pages:
            return "NO_RESULTS: Wikipedia page not found."
        extract = pages[0].get("extract", "").strip()
    except Exception as exc:
        logger.error("[tool:wikipedia_search] Extract error: %s", exc)
        return f"WIKIPEDIA_ERROR: {exc}"

    if not extract:
        return "NO_RESULTS: Wikipedia returned an empty article."

    max_chars = 4000
    trimmed = extract[:max_chars]
    if len(extract) > max_chars:
        trimmed += "\n[...truncated...]"

    result = f"Source: {page_url}\n\n{trimmed}"
    logger.info("[tool:wikipedia_search] Returning %d chars for page=%r", len(trimmed), page_title)
    return result


tool_list = [web_search, wikipedia_search]
TOOL_REGISTRY = {
    "web_search": web_search,
    "wikipedia_search": wikipedia_search,
}

TOOL_DISPLAY_NAMES = {
    "web_search": "Web Search",
    "wikipedia_search": "Wikipedia",
}


def get_tool_display_name(tool_name: str) -> str:
    if tool_name in TOOL_DISPLAY_NAMES:
        return TOOL_DISPLAY_NAMES[tool_name]
    return mcp_manager.get_display_name(tool_name)


# ---------------------------------------------------------------------------
# LLM Setup
# ---------------------------------------------------------------------------
model = ChatOllama(
    model="phi4-mini",
    temperature=0.1,    # low temperature -> deterministic, factual
    seed=42,            # reproducible outputs for identical prompts
    num_predict=1024,   # cap output tokens
)

# ---------------------------------------------------------------------------
# LangGraph (Preserved for compatibility)
# ---------------------------------------------------------------------------
class ChatState(TypedDict):
    messages: Annotated[list[BaseMessage], add_messages]
    tool_iterations: int


def chat_node(state: ChatState):
    messages = state["messages"]
    iterations = state.get("tool_iterations", 0)
    result = model.invoke(messages)
    return {"messages": [result], "tool_iterations": iterations}


checkpointer = MemorySaver()
graph = StateGraph(ChatState)
graph.add_node("chat_node", chat_node)
graph.add_edge(START, "chat_node")
graph.add_edge("chat_node", END)
chatbot = graph.compile(checkpointer=checkpointer)


# ---------------------------------------------------------------------------
# FastAPI App
# ---------------------------------------------------------------------------
load_dotenv()

@asynccontextmanager
async def lifespan(app: FastAPI):
    try:
        await mcp_manager.initialize()
        logger.info("Filesystem MCP Server initialized at startup with tools: %s", mcp_manager.list_tool_names())
    except Exception as exc:
        logger.warning("Filesystem MCP Server startup initialization deferred: %s", exc)
    yield


app = FastAPI(lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

DATABASE = "chat_memory.db"


def get_db():
    conn = sqlite3.connect(DATABASE)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    return conn


def initialize_db():
    conn = get_db()
    cursor = conn.cursor()

    cursor.execute("""
    CREATE TABLE IF NOT EXISTS chats (
        id TEXT PRIMARY KEY,
        title TEXT NOT NULL,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        summary TEXT DEFAULT ''
    )
    """)

    cursor.execute("""
    CREATE TABLE IF NOT EXISTS messages (
        id TEXT PRIMARY KEY,
        chat_id TEXT NOT NULL,
        content TEXT NOT NULL,
        sender TEXT NOT NULL,
        timestamp TEXT NOT NULL,
        is_error INTEGER DEFAULT 0,
        tools_used TEXT DEFAULT '[]',
        FOREIGN KEY(chat_id) REFERENCES chats(id) ON DELETE CASCADE
    )
    """)

    try:
        cursor.execute("ALTER TABLE messages ADD COLUMN tools_used TEXT DEFAULT '[]'")
        conn.commit()
    except sqlite3.OperationalError:
        pass

    conn.commit()
    conn.close()


initialize_db()


# ---------------------------------------------------------------------------
# Grounding Instructions
# ---------------------------------------------------------------------------
GROUNDING_INSTRUCTIONS = """
GROUNDING AND ACCURACY RULES (mandatory):
- ONLY state facts directly supported by evidence retrieved by your tools in this session.
- If tools returned NO_RESULTS or SEARCH_ERROR, explicitly say you could not find the information.
- NEVER invent movie titles, box-office figures, rankings, dates, or citations.
- If sources conflict, show both figures and note the discrepancy rather than picking one.
- For rankings: state the metric clearly (e.g. Worldwide Gross in Crore INR) and maintain the numerical order.
- Always provide the source URL for each factual claim you make.
- If you cannot establish 10 reliable entries, list only what the evidence confirms and explain the limitation.
"""


class MessageRequest(BaseModel):
    message: str


def get_current_time_iso():
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------
@app.get("/chats")
def get_chats():
    conn = get_db()
    cursor = conn.cursor()
    try:
        cursor.execute(
            "SELECT id, title, created_at, updated_at, summary FROM chats ORDER BY updated_at DESC"
        )
        chat_rows = cursor.fetchall()

        chats_list = []
        for row in chat_rows:
            chat_id = row["id"]
            cursor.execute(
                """
                SELECT id, content, sender, timestamp, is_error, tools_used
                FROM messages
                WHERE chat_id = ?
                ORDER BY timestamp ASC
                """,
                (chat_id,),
            )
            msg_rows = cursor.fetchall()

            messages = []
            for m in msg_rows:
                try:
                    tools_used = json.loads(m["tools_used"]) if m["tools_used"] else []
                except (json.JSONDecodeError, TypeError):
                    tools_used = []

                messages.append({
                    "id": m["id"],
                    "content": m["content"],
                    "sender": m["sender"],
                    "timestamp": m["timestamp"],
                    "isError": bool(m["is_error"]),
                    "toolsUsed": tools_used,
                })

            chats_list.append({
                "id": chat_id,
                "title": row["title"],
                "createdAt": row["created_at"],
                "updatedAt": row["updated_at"],
                "summary": row["summary"],
                "messages": messages,
            })
        return chats_list
    finally:
        conn.close()


@app.post("/chats/{chat_id}/message")
async def post_message(chat_id: str, payload: MessageRequest):
    async def event_stream():
        conn = get_db()
        cursor = conn.cursor()
        try:
            cursor.execute("SELECT id, title, summary FROM chats WHERE id = ?", (chat_id,))
            chat_row = cursor.fetchone()

            chat_title = ""
            summary = ""
            now_time = get_current_time_iso()

            if not chat_row:
                chat_title = payload.message[:40] + (
                    "..." if len(payload.message) > 40 else ""
                )
                cursor.execute(
                    "INSERT INTO chats (id, title, created_at, updated_at, summary) VALUES (?, ?, ?, ?, ?)",
                    (chat_id, chat_title, now_time, now_time, ""),
                )
                yield f"data: {json.dumps({'title': chat_title})}\n\n"
            else:
                chat_title = chat_row["title"]
                summary = chat_row["summary"]
                cursor.execute(
                    "UPDATE chats SET updated_at = ? WHERE id = ?", (now_time, chat_id)
                )

            # Save user message
            user_msg_id = f"msg-{int(datetime.now().timestamp()*1000)}"
            cursor.execute(
                "INSERT INTO messages (id, chat_id, content, sender, timestamp, is_error, tools_used) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (user_msg_id, chat_id, payload.message, "user", now_time, 0, "[]"),
            )
            conn.commit()

            # Retrieve recent conversation history, sanitizing out corrupted raw tool calls
            cursor.execute(
                """
                SELECT content, sender
                FROM messages
                WHERE chat_id = ?
                ORDER BY timestamp ASC
                """,
                (chat_id,),
            )
            all_msgs = cursor.fetchall()
            recent_msgs_rows = all_msgs[-10:]

            recent_messages = []
            for r in recent_msgs_rows:
                content = r["content"]
                # Skip any historical message that contains raw tool-call tags or unhandled JSON
                if content.strip().startswith(('[{"name"', '{"name"', '<|tool_call|>', 'ACTION:')):
                    continue
                if r["sender"] == "user":
                    recent_messages.append(HumanMessage(content=content))
                else:
                    recent_messages.append(AIMessage(content=content))

            # Ensure MCP tools are ready
            if not mcp_manager._initialized:
                try:
                    await mcp_manager.initialize()
                except Exception as mcp_err:
                    logger.warning("Could not initialize MCP server on-demand: %s", mcp_err)

            # System prompt with web/wiki tools + self-hosted free-tier Filesystem MCP tools
            system_prompt = f"""You are a helpful, intelligent, and context-aware AI assistant.

You have two sources of background context:
1. Long-Term Memory (Conversation Summary):
{summary if summary else "(No memory yet)"}

2. Immediate Context (Recent Messages): the recent flow of this chat session.

TOOL SELECTION RULES (read carefully):
- Only call a tool when it is genuinely needed to answer the user's request.
- For casual conversation, greetings, or general explanations/coding help that do not need live data or local files, answer directly WITHOUT calling any tool.
- For general knowledge, biographies, people, movies, rankings, news, or external facts NOT in your local files: use `wikipedia_search` or `web_search`.
- ONLY use Filesystem MCP tools when the user explicitly asks about local files, directories, code, or documents in the workspace. NEVER use Filesystem MCP tools to look up people, celebrities, general facts, or web topics.

WEB & ENCYCLOPEDIC TOOLS:
- wikipedia_search(query): retrieve encyclopedic Wikipedia content, biographies, and verified structured ranking tables.
- web_search(query): search DuckDuckGo for current news, recent releases, articles, and general web information.

{mcp_manager.get_prompt_documentation()}

HOW TO CALL A TOOL:
Reply in this EXACT format:
ACTION: <tool_name>
QUERY: <search query>

(For Filesystem MCP tools that take JSON parameters, you can use ARGS:)
ACTION: <mcp_tool_name>
ARGS: {{"path": "{mcp_manager.allowed_dir}"}}

Examples:
- User asks "tell me about robert pattinson":
ACTION: wikipedia_search
QUERY: Robert Pattinson

- User asks "latest box office news":
ACTION: web_search
QUERY: latest box office news

- User asks "what files are in the backend folder?":
ACTION: list_directory
ARGS: {{"path": "backend"}}

When you have the facts you need (or if no tool is needed), provide your complete response directly in Markdown.
Do NOT output ACTION, QUERY, or ARGS when giving your final answer.

{GROUNDING_INSTRUCTIONS}

General guidelines:
- Format output clearly using Markdown (lists, bolding, tables, code blocks where appropriate).
- Cite source URLs for web/Wikipedia facts, and file paths when referencing local workspace files.
"""

            logger.info("[request] chat_id=%s message=%r", chat_id, payload.message[:80])

            executed_tool_calls = set()
            iterations = 0
            tools_used = []
            full_reply = ""
            is_error = 0

            # Agent messages for iterative execution
            agent_messages = (
                [SystemMessage(content=system_prompt)]
                + recent_messages[:-1]
                + [HumanMessage(content=payload.message)]
            )

            # Iterative agent execution loop
            while iterations < MAX_TOOL_ITERATIONS:
                logger.info("[agent_loop] Iteration %d: invoking LLM", iterations)
                try:
                    llm_resp = await model.ainvoke(agent_messages)
                    content = llm_resp.content or ""
                except Exception as exc:
                    logger.error("[agent_loop] Model invocation error: %s", exc)
                    break

                tool_name, tool_args = parse_tool_invocation(content)
                is_mcp = bool(
                    tool_name
                    and (
                        tool_name in mcp_manager.tools
                        or tool_name.startswith(
                            (
                                "read_",
                                "list_",
                                "write_",
                                "edit_",
                                "search_",
                                "create_",
                                "move_",
                                "get_",
                                "directory_",
                            )
                        )
                    )
                )
                is_local = bool(tool_name and tool_name in TOOL_REGISTRY)

                if not tool_name or (not is_mcp and not is_local):
                    # Model gave a direct text response or no valid tool was requested
                    break

                display_name = get_tool_display_name(tool_name)

                if is_mcp:
                    norm_args = mcp_manager.normalize_arguments(tool_name, tool_args)
                    call_key = (tool_name, json.dumps(norm_args, sort_keys=True))
                else:
                    norm_args = str(tool_args).strip().lower()
                    call_key = (tool_name, norm_args)

                if display_name not in tools_used:
                    tools_used.append(display_name)
                    yield f"data: {json.dumps({'tool_used': display_name})}\n\n"
                    yield f"data: {json.dumps({'clear_content': True})}\n\n"

                if call_key in executed_tool_calls:
                    logger.warning("[agent_loop] Repeated tool call detected: %s(%r)", tool_name, tool_args)
                    tool_result = (
                        f"TOOL_ALREADY_CALLED: You already called '{tool_name}' with these arguments. "
                        "Use the retrieved information above to construct your final answer."
                    )
                else:
                    executed_tool_calls.add(call_key)
                    logger.info("[agent_loop] Executing tool=%s args=%r", tool_name, tool_args)
                    try:
                        if is_mcp:
                            tool_result = await mcp_manager.execute_tool(tool_name, tool_args)
                        else:
                            tool_fn = TOOL_REGISTRY[tool_name]
                            tool_result = tool_fn.invoke(tool_args)
                    except Exception as exc:
                        logger.error("[agent_loop] Tool execution error: %s", exc)
                        tool_result = f"TOOL_ERROR: {exc}"
                    logger.info("[agent_loop] Tool result preview: %r", str(tool_result)[:200])

                args_str = json.dumps(tool_args) if isinstance(tool_args, dict) else str(tool_args)
                agent_messages.append(AIMessage(content=f"ACTION: {tool_name}\nARGS: {args_str}"))
                agent_messages.append(
                    HumanMessage(
                        content=(
                            f"[TOOL RESULT for {tool_name}]:\n{tool_result}\n\n"
                            "Now provide your final answer to the user based on the tool results above, "
                            "or if additional information is needed, call another tool."
                        )
                    )
                )
                iterations += 1

            if iterations >= MAX_TOOL_ITERATIONS:
                logger.warning("[agent_loop] Iteration cap reached (%d)", iterations)
                agent_messages.append(
                    HumanMessage(
                        content=(
                            "[SYSTEM]: You have reached the maximum tool iteration limit. "
                            "Provide your final answer NOW using ONLY the facts and sources retrieved above. "
                            "Do NOT request any more tool calls."
                        )
                    )
                )

            # Stream final response to user, filtering out raw tool-call tags/JSON
            logger.info("[agent_loop] Streaming final answer to user")
            raw_accumulated = ""
            streamed_len = 0

            try:
                async for chunk in model.astream(agent_messages):
                    chunk_text = chunk.content if isinstance(chunk, AIMessage) else str(chunk)
                    if chunk_text:
                        raw_accumulated += chunk_text
                        clean_text = strip_json_and_tool_tags(raw_accumulated)
                        new_text = clean_text[streamed_len:]
                        if new_text:
                            full_reply += new_text
                            streamed_len = len(clean_text)
                            yield f"data: {json.dumps({'chunk': new_text})}\n\n"

                # Check for any remaining clean text not yet yielded
                remaining_clean = strip_json_and_tool_tags(raw_accumulated)
                if len(remaining_clean) > streamed_len:
                    rem = remaining_clean[streamed_len:]
                    full_reply += rem
                    yield f"data: {json.dumps({'chunk': rem})}\n\n"

                # Fallback if reply was entirely filtered or empty
                if not full_reply.strip():
                    fallback = "I was unable to retrieve sufficient factual evidence to answer your question."
                    full_reply = fallback
                    yield f"data: {json.dumps({'chunk': fallback})}\n\n"

            except Exception as e:
                logger.error("[agent_loop] Error during final streaming: %s", e, exc_info=True)
                full_reply = f"Error communicating with AI: {str(e)}"
                is_error = 1
                yield f"data: {json.dumps({'error': str(e)})}\n\n"

            logger.info(
                "[response] chat_id=%s tools=%s reply_preview=%r",
                chat_id,
                tools_used,
                full_reply[:120],
            )

            # Save assistant reply to DB
            assist_msg_id = f"msg-{int(datetime.now().timestamp()*1000)}-assistant"
            assist_time = get_current_time_iso()
            cursor.execute(
                "INSERT INTO messages (id, chat_id, content, sender, timestamp, is_error, tools_used) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    assist_msg_id,
                    chat_id,
                    full_reply,
                    "assistant",
                    assist_time,
                    is_error,
                    json.dumps(tools_used),
                ),
            )
            conn.commit()

            # Auto-summarise when conversation history grows long
            if len(all_msgs) > 12 and is_error == 0:
                msgs_to_summarize = all_msgs[:-6]
                segment_text = []
                for r in msgs_to_summarize:
                    role = "Human" if r["sender"] == "user" else "AI"
                    segment_text.append(f"{role}: {r['content']}")
                segment_str = "\n".join(segment_text)

                summary_prompt = f"""You are maintaining long-term memory for a chatbot conversation.

Current Summary:
{summary if summary else "(No summary yet)"}

New Conversation Segment:
{segment_str}

Update the summary to include any new key information.

Rules:
- Format as a bulleted list categorised by:
  * User Preferences
  * Key Facts
  * Progress/Goals
- Keep concise; omit small talk and repetition.
"""
                try:
                    summary_response = await model.ainvoke(summary_prompt)
                    new_summary = summary_response.content
                    cursor.execute(
                        "UPDATE chats SET summary = ? WHERE id = ?", (new_summary, chat_id)
                    )
                    conn.commit()
                except Exception as e:
                    logger.warning("[summarise] Failed to update summary: %s", e)

            yield "data: [DONE]\n\n"
        finally:
            conn.close()

    return StreamingResponse(event_stream(), media_type="text/event-stream")


@app.delete("/chats/{chat_id}")
def delete_chat(chat_id: str):
    conn = get_db()
    cursor = conn.cursor()
    try:
        cursor.execute("SELECT id FROM chats WHERE id = ?", (chat_id,))
        if not cursor.fetchone():
            raise HTTPException(status_code=404, detail="Chat not found")
        cursor.execute("DELETE FROM chats WHERE id = ?", (chat_id,))
        conn.commit()
        return {"status": "success"}
    finally:
        conn.close()


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("main:app", host="127.0.0.1", port=8000, reload=True)
