import { useState, useCallback } from 'react';
import { Chat, Message } from '../types/chat';

const MAX_SAVED_CHATS = 10;

type StoredMessage = Omit<Message, 'timestamp'> & { timestamp: string | Date };
type StoredChat = Omit<Chat, 'messages' | 'createdAt' | 'updatedAt'> & {
  messages: StoredMessage[];
  createdAt: string | Date;
  updatedAt: string | Date;
};

export function useChat() {
  const [currentChatId, setCurrentChatId] = useState<string | null>(null);
  const [isLoading, setIsLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [lastUserMessage, setLastUserMessage] = useState<string | null>(null);

const sendMessage = useCallback(async (content: string) => {
  let chatId = currentChatId;
  if (!chatId) {
    chatId = `chat-${Date.now()}`;
    setCurrentChatId(chatId);
  }

  const userMessage: Message = {
    id: `msg-${Date.now()}`,
    content,
    sender: 'user',
    timestamp: new Date(),
  };

  setError(null);
  setLastUserMessage(content);

  // Capture history BEFORE updating state (stale closure safe)

  setIsLoading(true);

  try {
    const response = await fetch('/chat', {
      method: 'GET',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        user_input: content,             
      }),
    });

    if (!response || !response.json()) {
      const errorPayload = await response.json().catch(() => null);
      throw new Error(errorPayload?.error || 'Chat request failed');
    }

    const data = await response.json();
    const reply = data?.reply?.trim();

    if (!reply) throw new Error('Empty response from API');

    const assistantMessage: Message = {
      id: `msg-${Date.now()}-assistant`,
      content: reply,
      sender: 'assistant',
      timestamp: new Date(),
    };
    
  } catch (err) {
    const message = err instanceof Error ? err.message : 'Unexpected error';
    setError(message);

    const errorMessage: Message = {
      id: `msg-${Date.now()}-error`,
      content: "Something went wrong. The assistant couldn't respond.",
      sender: 'assistant',
      timestamp: new Date(),
      isError: true,
    };

  } finally {
    setIsLoading(false);
  }

  const retryLastMessage = useCallback(() => {
    if (!lastUserMessage || isLoading) return;
    void sendMessage(lastUserMessage);
  }, [isLoading, lastUserMessage, sendMessage]);
  const selectChat = useCallback((chatId: string) => {
    setCurrentChatId(chatId);
  }, []);

  const startNewChat = useCallback(() => {
    setCurrentChatId(null);
    setError(null);
    setLastUserMessage(null);
  }, []);

  const deleteChat = useCallback((chatId: string) => {

    if (currentChatId === chatId) {
      setCurrentChatId(null);
    }

  return {
    currentChatId,
    isLoading,
    error,
    lastUserMessage,
    sendMessage,
    retryLastMessage,
    selectChat,
    startNewChat,
    deleteChat,
  };