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
              toolsUsed: m.toolsUsed || [],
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

      const assistantMsgId = `msg-${Date.now()}-assistant`;
      const assistantMessage: Message = {
        id: assistantMsgId,
        content: '',
        sender: 'assistant',
        timestamp: new Date(),
        toolsUsed: [],
      };

      setChats(prevChats => {
        const chatIndex = prevChats.findIndex(chat => chat.id === chatId);
        if (chatIndex >= 0) {
          const updatedChats = [...prevChats];
          updatedChats[chatIndex] = {
            ...updatedChats[chatIndex],
            messages: [...updatedChats[chatIndex].messages, assistantMessage],
            updatedAt: new Date(),
          };
          return updatedChats;
        }
        return prevChats;
      });

      const reader = response.body?.getReader();
      const decoder = new TextDecoder();
      if (!reader) throw new Error('No response body');

      let reply = '';
      let buffer = '';
      let accumulatedTools: string[] = [];

      while (true) {
        const { done, value } = await reader.read();
        if (done) break;

        buffer += decoder.decode(value, { stream: true });
        const lines = buffer.split('\n');

        // Keep the last incomplete line in the buffer
        buffer = lines.pop() || '';

        for (const line of lines) {
          if (line.startsWith('data: ')) {
            const dataStr = line.substring(6).trim();
            if (dataStr === '[DONE]') break;
            if (!dataStr) continue;

            try {
              const data = JSON.parse(dataStr);
              if (data.clear_content) {
                // Tools were invoked — clear the pre-tool "thinking" text
                reply = '';
                setChats(prevChats => {
                  const chatIndex = prevChats.findIndex(chat => chat.id === chatId);
                  if (chatIndex >= 0) {
                    const updatedChats = [...prevChats];
                    const msgIndex = updatedChats[chatIndex].messages.findIndex(m => m.id === assistantMsgId);
                    if (msgIndex >= 0) {
                      const updatedMessages = [...updatedChats[chatIndex].messages];
                      updatedMessages[msgIndex] = { ...updatedMessages[msgIndex], content: '' };
                      updatedChats[chatIndex] = { ...updatedChats[chatIndex], messages: updatedMessages };
                    }
                    return updatedChats;
                  }
                  return prevChats;
                });
              } else if (data.tool_used) {
                // A tool was invoked — accumulate it and update the message
                if (!accumulatedTools.includes(data.tool_used)) {
                  accumulatedTools = [...accumulatedTools, data.tool_used];
                }
                setChats(prevChats => {
                  const chatIndex = prevChats.findIndex(chat => chat.id === chatId);
                  if (chatIndex >= 0) {
                    const updatedChats = [...prevChats];
                    const msgIndex = updatedChats[chatIndex].messages.findIndex(m => m.id === assistantMsgId);
                    if (msgIndex >= 0) {
                      const updatedMessages = [...updatedChats[chatIndex].messages];
                      updatedMessages[msgIndex] = { ...updatedMessages[msgIndex], toolsUsed: [...accumulatedTools] };
                      updatedChats[chatIndex] = { ...updatedChats[chatIndex], messages: updatedMessages };
                    }
                    return updatedChats;
                  }
                  return prevChats;
                });
              } else if (data.chunk) {
                reply += data.chunk;
                setChats(prevChats => {
                  const chatIndex = prevChats.findIndex(chat => chat.id === chatId);
                  if (chatIndex >= 0) {
                    const updatedChats = [...prevChats];
                    const msgIndex = updatedChats[chatIndex].messages.findIndex(m => m.id === assistantMsgId);
                    if (msgIndex >= 0) {
                      const updatedMessages = [...updatedChats[chatIndex].messages];
                      updatedMessages[msgIndex] = { ...updatedMessages[msgIndex], content: reply };
                      updatedChats[chatIndex] = {
                        ...updatedChats[chatIndex],
                        messages: updatedMessages
                      };
                    }
                    return updatedChats;
                  }
                  return prevChats;
                });
              } else if (data.title) {
                setChats(prevChats => {
                  const chatIndex = prevChats.findIndex(chat => chat.id === chatId);
                  if (chatIndex >= 0) {
                    const updatedChats = [...prevChats];
                    updatedChats[chatIndex] = {
                      ...updatedChats[chatIndex],
                      title: data.title
                    };
                    return updatedChats;
                  }
                  return prevChats;
                });
              } else if (data.error) {
                throw new Error(data.error);
              }
            } catch (e) {
              if (e instanceof Error && e.message !== 'Unexpected end of JSON input') {
                if (dataStr.includes('error')) throw e;
              }
            }
          }
        }
      }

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