import { useState } from 'react';
import { Check, Copy, Search, BookOpen } from 'lucide-react';
import ReactMarkdown from 'react-markdown';
import { Message } from '../types/chat';

interface ChatMessageProps {
  role: Message['sender'];
  content: string;
  timestamp?: Date;
  toolsUsed?: string[];
}

function formatTimestamp(timestamp?: Date) {
  if (!timestamp) return '';
  return timestamp.toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' });
}

/** Return an icon for a known tool name. */
function getToolIcon(toolName: string) {
  const lower = toolName.toLowerCase();
  if (lower.includes('search') || lower.includes('duckduckgo')) {
    return <Search className="w-3 h-3" />;
  }
  if (lower.includes('wiki')) {
    return <BookOpen className="w-3 h-3" />;
  }
  return <Search className="w-3 h-3" />;
}

export default function ChatMessage({ role, content, timestamp, toolsUsed }: ChatMessageProps) {
  const isUser = role === 'user';
  const timeLabel = formatTimestamp(timestamp);
  const [copied, setCopied] = useState(false);

  const handleCopy = async () => {
    try {
      await navigator.clipboard.writeText(content);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1500);
    } catch {
      // Ignore clipboard errors silently.
    }
  };

  const hasTools = !isUser && toolsUsed && toolsUsed.length > 0;

  return (
    <div className={`flex gap-3 ${isUser ? 'justify-end' : 'justify-start'}`}>
      {!isUser && (
        <div className="flex-shrink-0">
          <div className="w-7 h-7 bg-indigo-600 rounded-full flex items-center justify-center">
            <span className="text-white text-xs font-semibold">A</span>
          </div>
        </div>
      )}

      <div className={`max-w-[75%] ${isUser ? 'order-2' : ''}`}>
        {/* Tool usage badge(s) — shown above the message bubble */}
        {hasTools && (
          <div className="flex flex-wrap gap-1.5 mb-1.5">
            {toolsUsed!.map((tool) => (
              <span
                key={tool}
                className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-xs font-medium bg-amber-50 text-amber-700 border border-amber-200"
              >
                {getToolIcon(tool)}
                {tool}
              </span>
            ))}
          </div>
        )}

        <div
          className={`relative group px-4 py-3 rounded-2xl text-sm leading-relaxed whitespace-pre-wrap ${isUser
              ? 'bg-indigo-600 text-white rounded-tr-none ml-auto'
              : 'bg-white text-gray-900 border border-gray-200 rounded-tl-none'
            }`}
        >
          {!isUser && (
            <button
              type="button"
              onClick={handleCopy}
              title="Copy response"
              className="absolute top-2 right-2 opacity-0 group-hover:opacity-100 p-1 rounded text-gray-500 hover:text-gray-700 hover:bg-gray-100 transition-all duration-200"
            >
              {copied ? <Check className="w-3.5 h-3.5" /> : <Copy className="w-3.5 h-3.5" />}
            </button>
          )}
          {isUser ? (
            content
          ) : (
            <div className="prose prose-sm max-w-none text-gray-800">
              <ReactMarkdown>{content}</ReactMarkdown>
            </div>
          )}
        </div>
        {timeLabel && (
          <div className={`text-xs text-gray-400 mt-1 ${isUser ? 'text-right' : 'text-left'}`}>
            {timeLabel}
          </div>
        )}
      </div>
    </div>
  );
}
