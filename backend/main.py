from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from langchain_ollama import ChatOllama
from langchain_core.messages import (
    HumanMessage,
    AIMessage,
    SystemMessage,
    BaseMessage,
)
import sqlite3
import json
from datetime import datetime, timezone
from typing import TypedDict, Annotated

from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import state, END, START, StateGraph
from langgraph.graph.message import add_messages

class ChatState(TypedDict):
    messages: Annotated[list[BaseMessage], add_messages]

model = ChatOllama(model='mistral:latest')

def chat_node(state: ChatState):
    messages = state['messages']
    result = model.invoke(messages)
    return {'messages': [result]}

checkpointer = MemorySaver()
graph = StateGraph(ChatState)
graph.add_node('chat_node', chat_node)
graph.add_edge(START, 'chat_node')
graph.add_edge('chat_node', END)
chatbot = graph.compile(checkpointer=checkpointer)


load_dotenv()

app = FastAPI()

# Add CORS Middleware to support any cross-origin requests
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
    
    # Create chats table
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS chats (
        id TEXT PRIMARY KEY,
        title TEXT NOT NULL,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        summary TEXT DEFAULT ''
    )
    """)
    
    # Create messages table
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS messages (
        id TEXT PRIMARY KEY,
        chat_id TEXT NOT NULL,
        content TEXT NOT NULL,
        sender TEXT NOT NULL,
        timestamp TEXT NOT NULL,
        is_error INTEGER DEFAULT 0,
        FOREIGN KEY(chat_id) REFERENCES chats(id) ON DELETE CASCADE
    )
    """)
    
    conn.commit()
    conn.close()

# Initialize DB on start
initialize_db()

class MessageRequest(BaseModel):
    message: str

def get_current_time_iso():
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")

@app.get("/chats")
def get_chats():
    conn = get_db()
    cursor = conn.cursor()
    try:
        # Fetch all chats ordered by updated_at descending
        cursor.execute("SELECT id, title, created_at, updated_at, summary FROM chats ORDER BY updated_at DESC")
        chat_rows = cursor.fetchall()
        
        chats_list = []
        for row in chat_rows:
            chat_id = row["id"]
            # Fetch messages for this chat
            cursor.execute("""
                SELECT id, content, sender, timestamp, is_error 
                FROM messages 
                WHERE chat_id = ? 
                ORDER BY timestamp ASC
            """, (chat_id,))
            msg_rows = cursor.fetchall()
            
            messages = []
            for m in msg_rows:
                messages.append({
                    "id": m["id"],
                    "content": m["content"],
                    "sender": m["sender"],
                    "timestamp": m["timestamp"],
                    "isError": bool(m["is_error"])
                })
                
            chats_list.append({
                "id": chat_id,
                "title": row["title"],
                "createdAt": row["created_at"],
                "updatedAt": row["updated_at"],
                "summary": row["summary"],
                "messages": messages
            })
        return chats_list
    finally:
        conn.close()

@app.post("/chats/{chat_id}/message")
def post_message(chat_id: str, payload: MessageRequest):
    def event_stream():
        conn = get_db()
        cursor = conn.cursor()
        try:
            # 1. Check if chat exists, if not create it implicitly
            cursor.execute("SELECT id, title, summary FROM chats WHERE id = ?", (chat_id,))
            chat_row = cursor.fetchone()
            
            chat_title = ""
            summary = ""
            
            now_time = get_current_time_iso()
            if not chat_row:
                chat_title = payload.message[:40] + ("..." if len(payload.message) > 40 else "")
                cursor.execute(
                    "INSERT INTO chats (id, title, created_at, updated_at, summary) VALUES (?, ?, ?, ?, ?)",
                    (chat_id, chat_title, now_time, now_time, "")
                )
                yield f"data: {json.dumps({'title': chat_title})}\n\n"
            else:
                chat_title = chat_row["title"]
                summary = chat_row["summary"]
                # Update the updated_at timestamp
                cursor.execute("UPDATE chats SET updated_at = ? WHERE id = ?", (now_time, chat_id))
                
            # 2. Save user message to database
            user_msg_id = f"msg-{int(datetime.now().timestamp()*1000)}"
            cursor.execute(
                "INSERT INTO messages (id, chat_id, content, sender, timestamp, is_error) VALUES (?, ?, ?, ?, ?, ?)",
                (user_msg_id, chat_id, payload.message, "user", now_time, 0)
            )
            conn.commit()
            
            # 3. Retrieve chat history to construct conversation prompt
            cursor.execute("""
                SELECT content, sender 
                FROM messages 
                WHERE chat_id = ? 
                ORDER BY timestamp ASC
            """, (chat_id,))
            all_msgs = cursor.fetchall()
            
            # We only keep the last 10 messages for immediate LLM context window
            recent_msgs_rows = all_msgs[-10:]
            
            recent_messages = []
            for r in recent_msgs_rows:
                if r["sender"] == "user":
                    recent_messages.append(HumanMessage(content=r["content"]))
                else:
                    recent_messages.append(AIMessage(content=r["content"]))
                    
            # 4. Invoke LLM with System prompt, Summary and immediate context
            system_prompt = f"""You are a helpful, intelligent, and context-aware AI assistant.
To help you answer the user, you have two sources of context:
1. Long-Term Memory (Conversation Summary):
{summary if summary else "(No memory yet)"}

2. Immediate Context (Recent Messages): The recent flow of this specific chat session.

Instructions:
- Use both sources of context to provide relevant, personal, and helpful responses.
- Do NOT explicitly mention "According to the summary" or "My memory says". Integrate the knowledge naturally.
- Format your output clearly using Markdown (lists, bolding, code blocks where appropriate).
"""
            
            config = {'configurable': {'thread_id': chat_id}}
            full_reply = ""
            is_error = 0
            
            try:
                # Check if this thread has state. If not, seed it with the system prompt and previous history
                current_state = chatbot.get_state(config)
                if not current_state.values.get("messages"):
                    # recent_messages contains up to 10 messages, the last one is the CURRENT user message.
                    # So we seed with everything EXCEPT the last one.
                    history_to_seed = [SystemMessage(content=system_prompt)] + recent_messages[:-1]
                    if history_to_seed:
                        chatbot.update_state(config, {"messages": history_to_seed})
                
                # Now invoke with the latest user message via stream
                for chunk, metadata in chatbot.stream({"messages": [HumanMessage(content=payload.message)]}, config=config, stream_mode="messages"):
                    if chunk.content:
                        full_reply += chunk.content
                        yield f"data: {json.dumps({'chunk': chunk.content})}\n\n"
            except Exception as e:
                full_reply = f"Error communicating with AI: {str(e)}"
                is_error = 1
                yield f"data: {json.dumps({'error': str(e)})}\n\n"
                
            # 5. Save assistant reply to database
            assist_msg_id = f"msg-{int(datetime.now().timestamp()*1000)}-assistant"
            assist_time = get_current_time_iso()
            cursor.execute(
                "INSERT INTO messages (id, chat_id, content, sender, timestamp, is_error) VALUES (?, ?, ?, ?, ?, ?)",
                (assist_msg_id, chat_id, full_reply, "assistant", assist_time, is_error)
            )
            conn.commit()
            
            # 6. Check for auto-summarization
            # If the number of messages grows beyond 12, we update the summary with everything except the last 6 messages
            if len(all_msgs) > 12 and is_error == 0:
                # We summarize all messages before the last 6 messages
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
- Format the summary as a clear, bulleted list categorized by:
  * User Preferences: [e.g., programming languages, tone preferences]
  * Key Facts: [e.g., project names, setup details]
  * Progress/Goals: [e.g., current task being solved]
- Keep the summary concise and remove any small talk or repetition.
"""
                try:
                    summary_response = model.invoke(summary_prompt)
                    new_summary = summary_response.content
                    cursor.execute("UPDATE chats SET summary = ? WHERE id = ?", (new_summary, chat_id))
                    conn.commit()
                except Exception as e:
                    print(f"Failed to update summary: {e}")
                    
            yield "data: [DONE]\n\n"
        finally:
            conn.close()

    from fastapi.responses import StreamingResponse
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
