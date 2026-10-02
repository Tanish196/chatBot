# Local Chatbot Backend

A minimal, terminal-based local chatbot backend built in Python using `langchain_ollama` and `sqlite3`.
The backend uses a local Model via Ollama (e.g., Mistral) and persists conversation memory to a local SQLite database.

## Project Structure

```
7chatbot/
├── .env                # Environment variables
├── .gitignore          # Git ignored files for backend
├── .python-version     # Python version pinning
├── main.py             # Main entry point (REPL and SQLite integration)
├── pyproject.toml      # Python dependencies/build config
└── README.md           # This file
```

## Features

- **Local LLM Integration:** Connects to local models via Ollama (`mistral:latest`).
- **Memory Persistence:** Saves system prompts, summaries, and recent messages in a local SQLite file (`chat_memory.db`).
- **Auto-Summarization:** Summarizes older messages when the context window grows large to maintain historical awareness without overflowing tokens.

## Setup & Run

1. **Install Ollama** and pull the target model (e.g., `mistral:latest`):
   ```bash
   ollama run mistral
   ```
2. **Setup virtual environment & install requirements:**
   Using a tool like `uv` or standard virtualenv:
   ```bash
   python -m venv .venv
   source .venv/Scripts/activate  # Windows
   pip install -r requirements.txt # Or install based on pyproject.toml
   ```
3. **Run the chatbot REPL:**
   ```bash
   python main.py
   ```