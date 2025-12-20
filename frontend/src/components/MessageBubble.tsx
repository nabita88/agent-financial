import { memo, useEffect, useRef, useState } from 'react';
import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import { Prism as SyntaxHighlighter } from 'react-syntax-highlighter';
import { oneDark } from 'react-syntax-highlighter/dist/esm/styles/prism';
import { Message } from '../types';
import { copyToClipboard, cn } from '../utils/helpers';

interface MessageBubbleProps {
  message: Message;
  showMeta?: boolean;
  onRetry?: () => void;
}

export const MessageBubble = memo(function MessageBubble({
  message,
  showMeta = true,
  onRetry,
}: MessageBubbleProps) {
  const [copyStatus, setCopyStatus] = useState<'idle' | 'copied' | 'failed'>('idle');
  const copyResetTimerRef = useRef<number | null>(null);
  const isUser = message.role === 'user';

  useEffect(() => {
    return () => {
      if (copyResetTimerRef.current !== null) {
        window.clearTimeout(copyResetTimerRef.current);
      }
    };
  }, []);

  const handleCopy = async () => {
    const success = await copyToClipboard(message.content);
    setCopyStatus(success ? 'copied' : 'failed');

    if (copyResetTimerRef.current !== null) {
      window.clearTimeout(copyResetTimerRef.current);
    }
    copyResetTimerRef.current = window.setTimeout(() => {
      setCopyStatus('idle');
      copyResetTimerRef.current = null;
    }, 2000);
  };

  return (
    <div
      className={cn(
        'group py-6 px-4 md:px-8',
        isUser ? 'bg-chat-user' : 'bg-chat-assistant'
      )}
    >
      <div className="max-w-3xl mx-auto flex gap-4">
        {/* Avatar */}
        <div
          className={cn(
            'w-8 h-8 rounded-sm flex items-center justify-center flex-shrink-0 text-white text-sm font-medium',
            isUser ? 'bg-violet-600' : 'bg-teal-600'
          )}
        >
          {isUser ? 'U' : 'A'}
        </div>

        {/* Content */}
        <div className="flex-1 min-w-0">
          {/* Loading state */}
          {message.isLoading ? (
            <div className="flex items-center gap-1 text-gray-400">
              <div className="typing-dot w-2 h-2 bg-gray-400 rounded-full" />
              <div className="typing-dot w-2 h-2 bg-gray-400 rounded-full" />
              <div className="typing-dot w-2 h-2 bg-gray-400 rounded-full" />
            </div>
          ) : message.error ? (
            /* Error state */
            <div className="space-y-2">
              <div className="text-red-400 bg-red-500/10 border border-red-500/20 rounded-lg p-3">
                <div className="font-medium mb-1">오류 발생</div>
                <div className="text-sm">{message.error}</div>
              </div>
              {onRetry && (
                <button
                  type="button"
                  onClick={onRetry}
                  className="flex items-center gap-2 text-sm text-gray-400 hover:text-gray-200 transition-colors"
                >
                  <svg
                    className="w-4 h-4"
                    fill="none"
                    stroke="currentColor"
                    viewBox="0 0 24 24"
                  >
                    <path
                      strokeLinecap="round"
                      strokeLinejoin="round"
                      strokeWidth={2}
                      d="M4 4v5h.582m15.356 2A8.001 8.001 0 004.582 9m0 0H9m11 11v-5h-.581m0 0a8.003 8.003 0 01-15.357-2m15.357 2H15"
                    />
                  </svg>
                  다시 시도
                </button>
              )}
            </div>
          ) : (
            /* Message content */
            <>
              <div className="markdown-content">
                <ReactMarkdown
                  remarkPlugins={[remarkGfm]}
                  components={{
                    code({ className, children, ...props }) {
                      const match = /language-(\w+)/.exec(className || '');
                      const isInline = !match;

                      if (isInline) {
                        return (
                          <code className={className} {...props}>
                            {children}
                          </code>
                        );
                      }

                      return (
                        <SyntaxHighlighter
                          style={oneDark}
                          language={match[1]}
                          PreTag="div"
                        >
                          {String(children).replace(/\n$/, '')}
                        </SyntaxHighlighter>
                      );
                    },
                  }}
                >
                  {message.content}
                </ReactMarkdown>
              </div>

              {/* Metadata */}
              {showMeta && message.meta && !isUser && (
                <div className="mt-3 flex flex-wrap gap-2 text-xs">
                  {message.meta.task_route && (
                    <span className="px-2 py-1 bg-blue-500/20 text-blue-300 rounded">
                      {message.meta.task_route}
                    </span>
                  )}
                  {message.meta.query_type && (
                    <span className="px-2 py-1 bg-purple-500/20 text-purple-300 rounded">
                      {message.meta.query_type}
                    </span>
                  )}
                  {message.meta.drift_detected && (
                    <span className="px-2 py-1 bg-yellow-500/20 text-yellow-300 rounded">
                      drift detected
                    </span>
                  )}
                </div>
              )}

              {/* Actions */}
              <div className="mt-2 flex items-center gap-2 opacity-0 group-hover:opacity-100 group-focus-within:opacity-100 transition-opacity">
                <button
                  type="button"
                  onClick={handleCopy}
                  aria-label="메시지 복사"
                  className="p-1 text-gray-500 hover:text-gray-300 transition-colors"
                  title={copyStatus === 'failed' ? '복사 실패' : '복사'}
                >
                  {copyStatus === 'copied' ? (
                    <svg
                      className="w-4 h-4 text-green-400"
                      fill="none"
                      stroke="currentColor"
                      viewBox="0 0 24 24"
                    >
                      <path
                        strokeLinecap="round"
                        strokeLinejoin="round"
                        strokeWidth={2}
                        d="M5 13l4 4L19 7"
                      />
                    </svg>
                  ) : copyStatus === 'failed' ? (
                    <svg
                      className="w-4 h-4 text-red-400"
                      fill="none"
                      stroke="currentColor"
                      viewBox="0 0 24 24"
                    >
                      <path
                        strokeLinecap="round"
                        strokeLinejoin="round"
                        strokeWidth={2}
                        d="M6 18L18 6M6 6l12 12"
                      />
                    </svg>
                  ) : (
                    <svg
                      className="w-4 h-4"
                      fill="none"
                      stroke="currentColor"
                      viewBox="0 0 24 24"
                    >
                      <path
                        strokeLinecap="round"
                        strokeLinejoin="round"
                        strokeWidth={2}
                        d="M8 16H6a2 2 0 01-2-2V6a2 2 0 012-2h8a2 2 0 012 2v2m-6 12h8a2 2 0 002-2v-8a2 2 0 00-2-2h-8a2 2 0 00-2 2v8a2 2 0 002 2z"
                      />
                    </svg>
                  )}
                </button>
                <span className="sr-only" aria-live="polite">
                  {copyStatus === 'copied' && '메시지를 복사했습니다.'}
                  {copyStatus === 'failed' && '메시지를 복사하지 못했습니다.'}
                </span>
              </div>
            </>
          )}
        </div>
      </div>
    </div>
  );
});
