# Local Chat Assistant

A complete, full-stack, **local-first** chatbot application featuring a React/TypeScript frontend and a FastAPI backend with:
- **Agentic tool use** (web search, Wikipedia, and filesystem access via MCP)
- **Persistent, session-specific memory** backed by SQLite
- **Streaming responses** via Server-Sent Events (SSE)
- **Auto-summarization** of long conversation history

> All data stays on your machine. No cloud model APIs are used — the LLM runs locally through Ollama.

---

## Architecture Overview

```mermaid
graph TD
    A[React Frontend] <-->|SSE / REST API Calls| B[FastAPI Backend :8000]
    B <-->|LangChain Ollama| C[Local Ollama LLM - phi4-mini]
    B <-->|SQL Queries| D[SQLite — chat_memory.db]
    B <-->|DuckDuckGo HTTP| E[Web Search Tool]
    B <-->|Wikipedia HTTP API| F[Wikipedia Tool]
    B <-->|stdio MCP Protocol| G[Filesystem MCP Server]
    A --> |Vite /api Proxy| B
```

### 1. Frontend (`frontend/`)
| Concern | Choice |
|---|---|
| Framework | React 18 + TypeScript |
| Build tool | Vite 5 |
| Styling | Tailwind CSS 3 + `@tailwindcss/typography` |
| Icons | Heroicons v2 + Lucide React |
| Markdown rendering | `react-markdown` |
| State | Local React state via `useChat` custom hook |
| API communication | Native `fetch` + `ReadableStream` for SSE |

The frontend is a **pure presentation layer**. All chat state is hydrated from the backend on load; subsequent sends optimistically update local state while the SSE stream delivers chunks.

### 2. Backend (`backend/`)
| Concern | Choice |
|---|---|
| Framework | FastAPI + Uvicorn |
| LLM runtime | LangChain Ollama (`ChatOllama`) — model: `phi4-mini` |
| Agent orchestration | Custom iterative agent loop (up to 5 tool iterations) |
| Graph framework | LangGraph `StateGraph` (preserved for compatibility) |
| Database | SQLite3 (file: `chat_memory.db`) |
| Web search | `ddgs` (DuckDuckGo) |
| Wikipedia | Direct `requests` + `BeautifulSoup` parsing |
| Filesystem tools | `@modelcontextprotocol/server-filesystem` via `langchain-mcp-adapters` |
| Package manager | `uv` (Python) |

---

## Key Features

| Feature | Details |
|---|---|
| **Session Persistence** | All chats and messages stored in SQLite; nothing lost on page reload |
| **Isolated Session Memory** | Each chat has its own independent message history and long-term summary |
| **Sliding Context Window** | Only the last 10 messages are fed to the LLM per request |
| **Auto-Summarization** | When history exceeds 12 messages, older messages are summarized into categorized bullet points (User Preferences, Key Facts, Goals) stored in the DB |
| **Agentic Tool Use** | The backend runs a multi-iteration agent loop: the LLM can call web search, Wikipedia, and filesystem tools before producing a final answer |
| **Streaming Responses** | Responses are streamed token-by-token via Server-Sent Events (SSE) |
| **Tool Badges** | Frontend displays which tools were used for each response |
| **Vite API Proxy** | Frontend `/api` requests are proxied to FastAPI, eliminating CORS issues in development |
| **Deterministic LLM** | Low temperature (`0.1`) and fixed seed (`42`) for grounded, reproducible completions |
| **Grounding Instructions** | Strict system-level rules prevent the model from hallucinating facts |
| **Offline Detection** | Frontend detects offline status and shows a toast notification instead of sending |
| **Retry Support** | Users can retry the last failed message with one click |

---

## Agent & Tool System

The backend implements a **custom ReAct-style agent loop** (not bound to LangGraph's built-in agent executors):

```
User message
    │
    ▼
[System Prompt + Long-term Summary + Recent 10 Messages]
    │
    ▼
LLM invocation ──► Tool invocation detected?
    │                        │
    │  No (text answer)      │  Yes (up to MAX_TOOL_ITERATIONS = 5)
    │                        ▼
    │              Execute tool (web_search / wikipedia_search / MCP filesystem)
    │              Append tool result → re-invoke LLM
    │
    ▼
Stream final answer (token-by-token SSE) → save to DB
```

### Available Tools
| Tool | Implementation | Use Case |
|---|---|---|
| `web_search` | `ddgs` (DuckDuckGo) | Current events, news, rankings |
| `wikipedia_search` | Wikipedia REST API + BeautifulSoup | Encyclopedic facts, structured ranking tables |
| Filesystem MCP tools | `@modelcontextprotocol/server-filesystem` via stdio | Read/write/list local files and directories |

---

## Project Structure

```
chatBot/
├── backend/                    # FastAPI Python Backend
│   ├── main.py                 # API routes, DB layer, agent loop, LLM orchestration, tools
│   ├── mcp_client.py           # MCPClientManager — Filesystem MCP integration
│   ├── chat_memory.db          # SQLite database (auto-generated)
│   ├── test_tools.py           # Pytest test suite for tools
│   ├── pyproject.toml          # Python dependencies (uv / pip)
│   └── .env                    # Environment variables (MCP_FILESYSTEM_PATH, etc.)
├── frontend/                   # React TypeScript Frontend
│   ├── src/
│   │   ├── components/
│   │   │   ├── Sidebar.tsx         # Collapsible sidebar with chat list + relative timestamps
│   │   │   ├── ChatHeader.tsx      # Top bar with sidebar toggle, new chat, about
│   │   │   ├── ChatMessages.tsx    # Scrollable message list with auto-scroll
│   │   │   ├── ChatMessage.tsx     # Single message bubble (Markdown, tool badges, copy)
│   │   │   ├── ChatInput.tsx       # Textarea with Shift+Enter multiline, send button
│   │   │   ├── TypingIndicator.tsx # Animated typing dots while streaming
│   │   │   └── WelcomeScreen.tsx   # Greeting + suggested prompt cards
│   │   ├── hooks/
│   │   │   └── useChat.ts          # All API calls, SSE streaming, state management
│   │   ├── types/
│   │   │   └── chat.ts             # TypeScript interfaces: Message, Chat, SuggestedPrompt
│   │   ├── App.tsx                 # Root layout: sidebar, chat area, offline toast, about modal
│   │   └── main.tsx                # React entry point
│   ├── vite.config.ts              # Vite config + /api proxy to :8000
│   └── package.json                # Node.js dependencies
└── README.md                       # This file
```

---

## Setup & Running

### Prerequisites

1. **[Ollama](https://ollama.ai/)** installed and running. Pull the model:
   ```bash
   ollama pull phi4-mini
   ```
2. **Node.js** v18+ and **Python** 3.12+
3. **`uv`** (recommended Python package manager) or standard `pip`

---

### Step 1 — Start the Backend

```bash
cd backend

# Using uv (recommended)
uv venv
uv run main.py

# Or using standard venv
python -m venv .venv
.venv\Scripts\activate      # Windows
pip install -e .
python main.py
```

The backend starts at **`http://127.0.0.1:8000`** with hot-reload.

> **Note:** A `.env` file can set `MCP_FILESYSTEM_PATH` to control which directory the Filesystem MCP server can access (defaults to the project root).

---

### Step 2 — Start the Frontend

```bash
cd frontend
npm install
npm run dev
```

Open **`http://localhost:5173`** in your browser.

---

## API Endpoints

| Method | Endpoint | Description |
|---|---|---|
| `GET` | `/chats` | Returns all chats with their full message history |
| `POST` | `/chats/{chat_id}/message` | Send a message; returns SSE stream of response chunks |
| `DELETE` | `/chats/{chat_id}` | Delete a chat and all its messages (cascade) |

### SSE Event Types (POST `/chats/{chat_id}/message`)
| Event field | Meaning |
|---|---|
| `title` | Auto-generated chat title (emitted on first message) |
| `tool_used` | Name of a tool the agent just invoked |
| `clear_content` | Clears pre-tool "thinking" text from the UI |
| `chunk` | A streamed text token to append to the assistant message |
| `error` | An error occurred |
| `[DONE]` | Stream complete |

---

## Database Schema

```sql
CREATE TABLE chats (
    id         TEXT PRIMARY KEY,
    title      TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    summary    TEXT DEFAULT ''       -- Auto-generated long-term memory summary
);

CREATE TABLE messages (
    id         TEXT PRIMARY KEY,
    chat_id    TEXT NOT NULL,
    content    TEXT NOT NULL,
    sender     TEXT NOT NULL,        -- 'user' | 'assistant'
    timestamp  TEXT NOT NULL,
    is_error   INTEGER DEFAULT 0,
    tools_used TEXT DEFAULT '[]',    -- JSON array of display names
    FOREIGN KEY(chat_id) REFERENCES chats(id) ON DELETE CASCADE
);
```

---

## Configuration

| Variable | Location | Default | Description |
|---|---|---|---|
| `MCP_FILESYSTEM_PATH` | `backend/.env` | Project root | Directory Filesystem MCP server can access |
| `temperature` | `backend/main.py` | `0.1` | LLM temperature (low = deterministic) |
| `seed` | `backend/main.py` | `42` | LLM seed for reproducibility |
| `MAX_TOOL_ITERATIONS` | `backend/main.py` | `5` | Max agent tool-call rounds |
| `REQUEST_TIMEOUT` | `backend/main.py` | `15s` | Timeout for all outbound HTTP calls |
| Vite proxy target | `frontend/vite.config.ts` | `http://127.0.0.1:8000` | Backend URL for dev proxy |
