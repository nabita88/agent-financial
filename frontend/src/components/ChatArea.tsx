import { useState, useRef, useEffect, useCallback, FormEvent } from 'react';
import { useChatStore } from '../store/chatStore';
import { MessageBubble } from './MessageBubble';
import { sendQuery, extractAnswer, extractMeta } from '../utils/api';
import { cn } from '../utils/helpers';

export function ChatArea() {
  const [input, setInput] = useState('');
  const messagesEndRef = useRef<HTMLDivElement>(null);
  const textareaRef = useRef<HTMLTextAreaElement>(null);

  const {
    currentConversationId,
    getCurrentConversation,
    settings,
    isLoading,
    abortController,
    createConversation,
    addMessage,
    updateMessage,
    setLoading,
    setAbortController,
    toggleSidebar,
    toggleSettings,
    isSidebarOpen,
  } = useChatStore();

  const conversation = getCurrentConversation();

  // Auto-scroll to bottom
  useEffect(() => {
    messagesEndRef.current?.scrollIntoView({ behavior: 'smooth' });
  }, [conversation?.messages]);

  // Auto-resize textarea
  useEffect(() => {
    if (textareaRef.current) {
      textareaRef.current.style.height = 'auto';
      textareaRef.current.style.height = `${Math.min(textareaRef.current.scrollHeight, 200)}px`;
    }
  }, [input]);

  const submitMessage = useCallback(
    async (message: string) => {
      const trimmedInput = message.trim();
      if (!trimmedInput || isLoading) return;

      // Cancel any previous in-flight request.
      abortController?.abort();

      let convId = currentConversationId;
      if (!convId) {
        convId = createConversation();
      }

      addMessage(convId, {
        role: 'user',
        content: trimmedInput,
      });

      const assistantMsgId = addMessage(convId, {
        role: 'assistant',
        content: '',
        isLoading: true,
      });

      setInput('');
      setLoading(true);

      const controller = new AbortController();
      setAbortController(controller);

      try {
        const response = await sendQuery(trimmedInput, {
          baseUrl: settings.apiBaseUrl,
          trace: settings.trace,
          signal: controller.signal,
        });

        const answer = extractAnswer(response);
        const meta = extractMeta(response);

        updateMessage(convId, assistantMsgId, {
          content: answer,
          // Metadata is response data, not a presentation preference. Persist
          // it even while the metadata panel is hidden.
          meta,
          isLoading: false,
        });
      } catch (error) {
        if (error instanceof Error && error.name === 'AbortError') {
          updateMessage(convId, assistantMsgId, {
            content: '요청이 취소되었습니다.',
            isLoading: false,
          });
        } else {
          const errorMessage = error instanceof Error ? error.message : '알 수 없는 오류';
          updateMessage(convId, assistantMsgId, {
            content: '',
            error: errorMessage,
            isLoading: false,
          });
        }
      } finally {
        setLoading(false);
        setAbortController(null);
      }
    },
    [
      isLoading,
      abortController,
      currentConversationId,
      settings.apiBaseUrl,
      settings.trace,
      createConversation,
      addMessage,
      updateMessage,
      setLoading,
      setAbortController,
    ]
  );

  const handleSubmit = useCallback(
    (e?: FormEvent) => {
      e?.preventDefault();
      void submitMessage(input);
    },
    [input, submitMessage]
  );

  const handleRetry = useCallback(
    (originalMessage: string) => {
      // Retry the captured user message directly. Avoid querying an arbitrary
      // document-level form or depending on React state timing.
      void submitMessage(originalMessage);
    },
    [submitMessage]
  );

  const handleKeyDown = (e: React.KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault();
      handleSubmit();
    }
  };

  return (
    <div className="flex-1 flex flex-col h-full bg-chat-bg">
      {/* Header */}
      <header className="flex items-center justify-between px-4 py-3 border-b border-gray-700">
        <div className="flex items-center gap-3">
          {/* Mobile menu button */}
          <button
            type="button"
            onClick={toggleSidebar}
            aria-label={isSidebarOpen ? '사이드바 닫기' : '사이드바 열기'}
            title={isSidebarOpen ? '사이드바 닫기' : '사이드바 열기'}
            className="md:hidden p-2 text-gray-400 hover:text-gray-200 transition-colors"
          >
            <svg className="w-6 h-6" fill="none" stroke="currentColor" viewBox="0 0 24 24">
              <path
                strokeLinecap="round"
                strokeLinejoin="round"
                strokeWidth={2}
                d="M4 6h16M4 12h16M4 18h16"
              />
            </svg>
          </button>

          <h1 className="text-gray-200 font-medium truncate">
            {conversation?.title || 'Finance Query Chat'}
          </h1>
        </div>

        <div className="flex items-center gap-2">
          {/* Settings toggle (mobile) */}
          <button
            type="button"
            onClick={toggleSettings}
            aria-label="설정"
            className="p-2 text-gray-400 hover:text-gray-200 transition-colors"
            title="설정"
          >
            <svg className="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
              <path
                strokeLinecap="round"
                strokeLinejoin="round"
                strokeWidth={2}
                d="M12 6V4m0 2a2 2 0 100 4m0-4a2 2 0 110 4m-6 8a2 2 0 100-4m0 4a2 2 0 110-4m0 4v2m0-6V4m6 6v10m6-2a2 2 0 100-4m0 4a2 2 0 110-4m0 4v2m0-6V4"
              />
            </svg>
          </button>

          {/* Sidebar toggle (desktop) */}
          <button
            type="button"
            onClick={toggleSidebar}
            aria-label={isSidebarOpen ? '사이드바 닫기' : '사이드바 열기'}
            className="hidden md:block p-2 text-gray-400 hover:text-gray-200 transition-colors"
            title={isSidebarOpen ? '사이드바 닫기' : '사이드바 열기'}
          >
            <svg className="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
              <path
                strokeLinecap="round"
                strokeLinejoin="round"
                strokeWidth={2}
                d="M4 6h16M4 12h8m-8 6h16"
              />
            </svg>
          </button>
        </div>
      </header>

      {/* Messages */}
      <div className="flex-1 overflow-y-auto">
        {!conversation || conversation.messages.length === 0 ? (
          <div className="h-full flex items-center justify-center">
            <div className="text-center px-4">
              <div className="w-16 h-16 mx-auto mb-4 rounded-full bg-teal-600 flex items-center justify-center">
                <svg
                  className="w-8 h-8 text-white"
                  fill="none"
                  stroke="currentColor"
                  viewBox="0 0 24 24"
                >
                  <path
                    strokeLinecap="round"
                    strokeLinejoin="round"
                    strokeWidth={2}
                    d="M8 12h.01M12 12h.01M16 12h.01M21 12c0 4.418-4.03 8-9 8a9.863 9.863 0 01-4.255-.949L3 20l1.395-3.72C3.512 15.042 3 13.574 3 12c0-4.418 4.03-8 9-8s9 3.582 9 8z"
                  />
                </svg>
              </div>
              <h2 className="text-xl font-medium text-gray-200 mb-2">
                Finance Query Chat
              </h2>
              <p className="text-gray-400 max-w-md">
                금융 관련 질문을 입력하세요. 주가, 등락률, 기술적 분석 등 다양한 질의를 처리합니다.
              </p>
              <p className="mt-3 text-xs text-amber-300/90 max-w-md mx-auto">
                기본 로컬 실행은 2025-12-10~2025-12-12 합성 데모 데이터를 사용하며,
                실시간 시세가 아닙니다. 범위 밖 날짜는 조회 가능한 최신 날짜와 함께 안내합니다.
              </p>
              <div className="mt-6 flex flex-wrap justify-center gap-2">
                {[
                  '삼성전자 2025-12-12 종가는?',
                  '2025-12-12 등락률 7% 이상 종목',
                  '2025-12-12 RSI 70 이상 종목',
                ].map((example) => (
                  <button
                    key={example}
                    type="button"
                    onClick={() => setInput(example)}
                    className="px-3 py-2 text-sm bg-gray-700 hover:bg-gray-600 text-gray-300 rounded-lg transition-colors"
                  >
                    {example}
                  </button>
                ))}
              </div>
            </div>
          </div>
        ) : (
          <div className="divide-y divide-gray-700/50">
            {conversation.messages.map((message, index) => {
              const isLastAssistant =
                message.role === 'assistant' &&
                index === conversation.messages.length - 1;
              const prevUserMessage =
                index > 0 ? conversation.messages[index - 1] : null;

              return (
                <div key={message.id} className="group">
                  <MessageBubble
                    message={message}
                    showMeta={settings.showMeta}
                    onRetry={
                      isLastAssistant && message.error && prevUserMessage
                        ? () => handleRetry(prevUserMessage.content)
                        : undefined
                    }
                  />
                </div>
              );
            })}
            <div ref={messagesEndRef} />
          </div>
        )}
      </div>

      {/* Input */}
      <div className="border-t border-gray-700 p-4">
        <form onSubmit={handleSubmit} className="max-w-3xl mx-auto">
          <div className="relative flex items-end gap-2 bg-gray-700 rounded-xl border border-gray-600 focus-within:border-gray-500">
            <textarea
              ref={textareaRef}
              value={input}
              onChange={(e) => setInput(e.target.value)}
              onKeyDown={handleKeyDown}
              placeholder="메시지를 입력하세요..."
              aria-label="금융 질문 입력"
              rows={1}
              disabled={isLoading}
              className={cn(
                'flex-1 resize-none bg-transparent px-4 py-3 text-gray-100 placeholder-gray-400',
                'focus:outline-none max-h-[200px]',
                isLoading && 'opacity-50'
              )}
            />
            <button
              type="submit"
              aria-label={isLoading ? '응답 대기 중' : '메시지 전송'}
              title={isLoading ? '응답 대기 중' : '메시지 전송'}
              disabled={!input.trim() || isLoading}
              className={cn(
                'p-2 m-1 rounded-lg transition-colors',
                input.trim() && !isLoading
                  ? 'bg-teal-600 hover:bg-teal-500 text-white'
                  : 'bg-gray-600 text-gray-400 cursor-not-allowed'
              )}
            >
              {isLoading ? (
                <svg
                  className="w-5 h-5 animate-spin"
                  fill="none"
                  viewBox="0 0 24 24"
                >
                  <circle
                    className="opacity-25"
                    cx="12"
                    cy="12"
                    r="10"
                    stroke="currentColor"
                    strokeWidth="4"
                  />
                  <path
                    className="opacity-75"
                    fill="currentColor"
                    d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4zm2 5.291A7.962 7.962 0 014 12H0c0 3.042 1.135 5.824 3 7.938l3-2.647z"
                  />
                </svg>
              ) : (
                <svg
                  className="w-5 h-5"
                  fill="none"
                  stroke="currentColor"
                  viewBox="0 0 24 24"
                >
                  <path
                    strokeLinecap="round"
                    strokeLinejoin="round"
                    strokeWidth={2}
                    d="M12 19l9 2-9-18-9 18 9-2zm0 0v-8"
                  />
                </svg>
              )}
            </button>
          </div>
          <p className="text-center text-xs text-gray-500 mt-2">
            Enter로 전송, Shift+Enter로 줄바꿈
          </p>
        </form>
      </div>
    </div>
  );
}
