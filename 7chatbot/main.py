from dotenv import load_dotenv

from langchain_ollama import ChatOllama
from langchain_core.messages import (
    HumanMessage,
    AIMessage,
    SystemMessage,
)

import sqlite3
import json

load_dotenv()

def initialize_db():

    conn = sqlite3.connect("chat_memory.db")
    cursor = conn.cursor()

    cursor.execute("""
    CREATE TABLE IF NOT EXISTS chatbot_memory (
        id INTEGER PRIMARY KEY,
        system_prompt TEXT,
        summary TEXT,
        recent_messages TEXT
    )
    """)

    conn.commit()
    conn.close()

def save_memory(
    system_prompt,
    summary,
    recent_messages
):

    conn = sqlite3.connect("chat_memory.db")
    cursor = conn.cursor()

    messages_json = json.dumps(
        [
            {
                "type": msg.__class__.__name__,
                "content": msg.content
            }
            for msg in recent_messages
        ]
    )

    cursor.execute(
        """
        INSERT OR REPLACE INTO chatbot_memory
        (
            id,
            system_prompt,
            summary,
            recent_messages
        )
        VALUES (?, ?, ?, ?)
        """,
        (
            1,
            system_prompt,
            summary,
            messages_json
        )
    )

    conn.commit()
    conn.close()

def load_memory():

    conn = sqlite3.connect("chat_memory.db")
    cursor = conn.cursor()

    cursor.execute("""
    SELECT
        system_prompt,
        summary,
        recent_messages
    FROM chatbot_memory
    WHERE id = 1
    """)

    row = cursor.fetchone()

    conn.close()

    if row is None:
        return "", "", []

    system_prompt = row[0]
    summary = row[1]

    stored_messages = json.loads(
        row[2]
    )

    recent_messages = []

    for msg in stored_messages:

        if msg["type"] == "HumanMessage":
            recent_messages.append(
                HumanMessage(
                    content=msg["content"]
                )
            )

        elif msg["type"] == "AIMessage":
            recent_messages.append(
                AIMessage(
                    content=msg["content"]
                )
            )

    return (
        system_prompt,
        summary,
        recent_messages
    )

def format_messages(messages):

    formatted = []

    for msg in messages:

        if isinstance(msg, HumanMessage):
            formatted.append(
                f"Human: {msg.content}"
            )

        elif isinstance(msg, AIMessage):
            formatted.append(
                f"AI: {msg.content}"
            )

    return "\n".join(formatted)

def main():

    initialize_db()

    system_prompt, summary, recent_messages = load_memory()

    model = ChatOllama(
        model="mistral:latest"
    )

    if not system_prompt:

        system_prompt = input(
            "Give a base prompt to help AI decide the nature of this chat session:\n> "
        )

    print("\nType /bye to exit.\n")

    while True:

        user_input = input("You: ")

        if user_input.lower() == "/bye":
            print("Goodbye!")
            break

        recent_messages.append(
            HumanMessage(
                content=user_input
            )
        )

        messages = [
            SystemMessage(
                content=f"""
Base Prompt:
{system_prompt}

Conversation Summary:
{summary}

Use the summary as memory of older conversations.
Use recent messages for detailed context.
"""
            )
        ] + recent_messages

        response = model.invoke(messages)

        print(
            f"AI: {response.content}\n"
        )

        recent_messages.append(
            AIMessage(
                content=response.content
            )
        )

        if len(recent_messages) > 40:

            old_messages = (
                recent_messages[:-20]
            )

            old_chat_text = (
                format_messages(
                    old_messages
                )
            )

            summary_prompt = f"""
You are maintaining long-term memory for a chatbot.

Current Summary:
{summary}

New Conversation:
{old_chat_text}

Update the summary.

Rules:
- Preserve important user information.
- Preserve goals.
- Preserve preferences.
- Preserve important facts.
- Remove repetition.
- Remove small talk.
- Keep summary concise.
"""

            summary_response = model.invoke(
                summary_prompt
            )

            summary = (
                summary_response.content
            )

            recent_messages = (
                recent_messages[-20:]
            )

            print(
                "\n[Memory summarized]\n"
            )

        save_memory(
            system_prompt,
            summary,
            recent_messages
        )

if __name__ == "__main__":
    main()