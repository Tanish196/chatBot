# Local Chatbot Assistant

A complete, full-stack chatbot application featuring a responsive frontend UI and a robust FastAPI backend with persistent, session-specific memory using SQLite and LangChain Ollama.

---

## Architecture Overview

The project is split into two main components:

```mermaid
graph TD
    A[React Frontend] <-->|API Calls / Proxy| B[FastAPI Backend]
    B <-->|LangChain| C[Local Ollama LLM]
    B <-->|SQL Queries| D[SQLite Database]
```

### 1. Frontend (Frontend)
* **Tech Stack:** React, TypeScript, Vite, Tailwind CSS, Heroicons, Lucide-react, React-Markdown.
* **Role:** Pure presentation layer. It communicates with the backend via API endpoints, rendering messages dynamically with markdown formatting.
* **State Management:** Active session messages are held in local React state, which synchronizes on load and updates via backend API calls.

### 2. Backend (7chatbot)
* **Tech Stack:** Python, FastAPI, SQLite3, LangChain, LangChain Ollama.
* **Role:** Orchestrates database persistence, message serialization, LLM invocations, and memory management.
* **Database (`chat_memory.db`):** Stores separate chats and messages. Deleting a chat cascades to delete all its messages.

---

## Key Features

1. **Session Persistence:** All conversations and messages are persisted in a local SQLite database, meaning nothing is lost when the browser page is reloaded.
2. **Isolated Session Memory:** Each chat session in the sidebar operates with its own independent memory and system summary.
3. **Sliding Context Window:** The backend feeds the LLM only the last 10 messages of immediate context to prevent context window overflow.
4. **Auto-Summarization:** As conversation grows, messages older than the active sliding window are automatically summarized and stored as bulleted metadata (User Preferences, Key Facts, Goals) in the database.
5. **Vite API Proxying:** Frontend `/api` requests are proxied dynamically to the FastAPI server, preventing CORS issues in development.

---

## Setup & Running the Application

### Prerequisites

1. **Install Ollama** and download the Mistral model:
   ```bash
   # Make sure Ollama is installed and run:
   ollama run mistral:latest
   ```
2. **Node.js** (v18+) and **Python** (v3.12+) installed.

---

### Step 1: Start the Backend

1. Navigate to the `7chatbot` directory:
   ```bash
   cd 7chatbot
   ```
2. Setup your virtual environment and install packages (using `uv` is recommended):
   ```bash
   # Using uv (fastest)
   uv venv
   uv pip install -r pyproject.toml
   
   # Or using traditional python venv
   python -m venv .venv
   .venv\Scripts\activate
   pip install -e .
   ```
3. Copy/configure your `.env` file (ensure standard environment keys like `GOOGLE_API_KEY` are present if needed, though the chatbot runs locally on Ollama).
4. Run the backend server:
   ```bash
   uv run main.py
   ```
   *The backend will start running at `http://127.0.0.1:8000` with hot-reload enabled.*

---

### Step 2: Start the Frontend

1. Open a new terminal and navigate to the `Frontend` directory:
   ```bash
   cd Frontend
   ```
2. Install the frontend dependencies:
   ```bash
   npm install
   ```
3. Run the frontend development server:
   ```bash
   npm run dev
   ```
4. Open your browser to the URL printed in the console (usually `http://localhost:5173`).

---

## Project Structure

```
chatBot/
├── 7chatbot/              # FastAPI Python Backend
│   ├── chat_memory.db     # SQLite database (auto-generated)
│   ├── main.py            # Main API routes, DB layer, and LLM orchestration
│   ├── pyproject.toml     # Python dependencies configuration
│   └── README.md          # Backend detailed README
├── Frontend/              # React TypeScript Frontend
│   ├── src/
│   │   ├── components/    # Sidebar, ChatHeader, ChatInput, ChatMessage, etc.
│   │   ├── hooks/
│   │   │   └── useChat.ts # Hook synchronizing with backend APIs
│   │   ├── types/
│   │   └── App.tsx        # Main application layout wrapper
│   ├── vite.config.ts     # Vite configuration (includes /api proxying)
│   └── package.json       # Node.js dependencies
└── README.md              # Root documentation (This file)
```
