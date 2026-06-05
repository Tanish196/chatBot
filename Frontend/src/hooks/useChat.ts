import { useState, useEffect, useCallback } from 'react';
import { Chat, Message } from '../types/chat';

export function useChat() {
  const [chats, setChats] = useState<Chat[]>([]);
  const [currentChatId, setCurrentChatId] = useState<string | null>(null);
  const [isLoading, setIsLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [lastUserMessage, setLastUserMessage] = useState<string | null>(null);

  const currentChat = chats.find(chat => chat.id === currentChatId);

  // Load chat history from backend on mount
  useEffect(() => {
    let active = true;
    async function loadHistory() {
      try {
        const response = await fetch('/api/chats');
        if (response.ok && active) {
          const data = await response.json();
          const parsedChats = data.map((chat: any) => ({
            ...chat,
            createdAt: new Date(chat.createdAt),
            updatedAt: new Date(chat.updatedAt),
            messages: chat.messages.map((m: any) => ({
              ...m,
              timestamp: new Date(m.timestamp),
            })),
          }));
          setChats(parsedChats);
          if (parsedChats.length > 0) {
            setCurrentChatId(parsedChats[0].id);
          }
        }
      } catch (err) {
        console.error('Failed to load chat history from backend', err);
      }
    }
    void loadHistory();
    return () => {
      active = false;
    };
  }, []);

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

    // Optimistically add the user message
    setChats(prevChats => {
      const existingChatIndex = prevChats.findIndex(chat => chat.id === chatId);
      if (existingChatIndex >= 0) {
        const updatedChats = [...prevChats];
        updatedChats[existingChatIndex] = {
          ...updatedChats[existingChatIndex],
          messages: [...updatedChats[existingChatIndex].messages, userMessage],
          updatedAt: new Date(),
        };
        return updatedChats;
      } else {
        const newChat: Chat = {
          id: chatId!,
          title: content.slice(0, 40) + (content.length > 40 ? '...' : ''),
          messages: [userMessage],
          createdAt: new Date(),
          updatedAt: new Date(),
        };
        return [newChat, ...prevChats];
      }
    });

    setIsLoading(true);

    try {
      const response = await fetch(`/api/chats/${chatId}/message`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ message: content }),
      });

      if (!response.ok) {
        const errorPayload = await response.json().catch(() => null);
        throw new Error(errorPayload?.detail || 'Chat request failed');
      }

      const data = await response.json();
      const reply = data?.res?.trim();
      const updatedTitle = data?.title;

      if (!reply) throw new Error('Empty response from API');

      const assistantMessage: Message = {
        id: `msg-${Date.now()}-assistant`,
        content: reply,
        sender: 'assistant',
        timestamp: new Date(),
      };

      setChats(prevChats => {
        const chatIndex = prevChats.findIndex(chat => chat.id === chatId);
        if (chatIndex >= 0) {
          const updatedChats = [...prevChats];
          updatedChats[chatIndex] = {
            ...updatedChats[chatIndex],
            title: updatedTitle || updatedChats[chatIndex].title,
            messages: [...updatedChats[chatIndex].messages, assistantMessage],
            updatedAt: new Date(),
          };
          return updatedChats;
        }
        return prevChats;
      });

    } catch (err) {
      const message = err instanceof Error ? err.message : 'Unexpected error';
      setError(message);

      const errorMessage: Message = {
        id: `msg-${Date.now()}-error`,
        content: `Something went wrong: ${message}`,
        sender: 'assistant',
        timestamp: new Date(),
        isError: true,
      };

      setChats(prevChats => {
        const chatIndex = prevChats.findIndex(chat => chat.id === chatId);
        if (chatIndex >= 0) {
          const updatedChats = [...prevChats];
          updatedChats[chatIndex] = {
            ...updatedChats[chatIndex],
            messages: [...updatedChats[chatIndex].messages, errorMessage],
            updatedAt: new Date(),
          };
          return updatedChats;
        }
        return prevChats;
      });
    } finally {
      setIsLoading(false);
    }
  }, [currentChatId]);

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
    const performDelete = async () => {
      try {
        await fetch(`/api/chats/${chatId}`, {
          method: 'DELETE',
        });
      } catch (err) {
        console.error("Failed to delete chat from backend", err);
      }
    };
    void performDelete();

    setChats((prevChats) => {
      return prevChats.filter((chat) => chat.id !== chatId);
    });

    if (currentChatId === chatId) {
      setCurrentChatId(null);
    }
  }, [currentChatId]);

  return {
    chats,
    currentChat,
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
}