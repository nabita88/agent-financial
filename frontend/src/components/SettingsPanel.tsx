import { useState, useEffect } from 'react';
import { useChatStore } from '../store/chatStore';
import { checkHealth } from '../utils/api';
import { cn } from '../utils/helpers';

export function SettingsPanel() {
  const { settings, updateSettings, isSettingsOpen, toggleSettings } = useChatStore();

  const [localUrl, setLocalUrl] = useState(settings.apiBaseUrl);
  const [healthStatus, setHealthStatus] = useState<'unknown' | 'checking' | 'ok' | 'error'>(
    'unknown'
  );

  useEffect(() => {
    setLocalUrl(settings.apiBaseUrl);
  }, [settings.apiBaseUrl]);

  const handleUrlSave = () => {
    updateSettings({ apiBaseUrl: localUrl });
    setHealthStatus('unknown');
  };

  const handleHealthCheck = async () => {
    setHealthStatus('checking');
    const isHealthy = await checkHealth(localUrl);
    setHealthStatus(isHealthy ? 'ok' : 'error');
  };

  if (!isSettingsOpen) return null;

  return (
    <>
      {/* Overlay */}
      <div
        className="fixed inset-0 bg-black/50 z-50"
        onClick={toggleSettings}
      />

      {/* Panel */}
      <div className="fixed inset-y-0 right-0 w-full max-w-md bg-sidebar-bg z-50 shadow-xl flex flex-col">
        {/* Header */}
        <div className="flex items-center justify-between px-6 py-4 border-b border-sidebar-border">
          <h2 className="text-lg font-medium text-gray-200">설정</h2>
          <button
            type="button"
            onClick={toggleSettings}
            aria-label="설정 닫기"
            title="설정 닫기"
            className="p-2 text-gray-400 hover:text-gray-200 transition-colors"
          >
            <svg className="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
              <path
                strokeLinecap="round"
                strokeLinejoin="round"
                strokeWidth={2}
                d="M6 18L18 6M6 6l12 12"
              />
            </svg>
          </button>
        </div>

        {/* Content */}
        <div className="flex-1 overflow-y-auto p-6 space-y-6">
          {/* API Base URL */}
          <div className="space-y-3">
            <label htmlFor="api-base-url" className="block text-sm font-medium text-gray-300">
              API Base URL
            </label>
            <div className="flex gap-2">
              <input
                id="api-base-url"
                type="text"
                value={localUrl}
                onChange={(e) => setLocalUrl(e.target.value)}
                placeholder="http://localhost:8000"
                className="flex-1 px-3 py-2 bg-gray-700 border border-gray-600 rounded-lg text-gray-200 placeholder-gray-500 focus:outline-none focus:border-gray-500 text-sm"
              />
              <button
                type="button"
                onClick={handleUrlSave}
                disabled={localUrl === settings.apiBaseUrl}
                className={cn(
                  'px-4 py-2 rounded-lg text-sm font-medium transition-colors',
                  localUrl !== settings.apiBaseUrl
                    ? 'bg-teal-600 hover:bg-teal-500 text-white'
                    : 'bg-gray-700 text-gray-500 cursor-not-allowed'
                )}
              >
                저장
              </button>
            </div>

            {/* Health Check */}
            <div className="flex items-center gap-3">
              <button
                type="button"
                onClick={handleHealthCheck}
                disabled={healthStatus === 'checking'}
                className="px-3 py-1.5 bg-gray-700 hover:bg-gray-600 text-gray-300 rounded-lg text-sm transition-colors"
              >
                {healthStatus === 'checking' ? '확인 중...' : 'Health Check'}
              </button>
              <span
                className={cn(
                  'text-sm',
                  healthStatus === 'ok' && 'text-green-400',
                  healthStatus === 'error' && 'text-red-400',
                  healthStatus === 'unknown' && 'text-gray-500',
                  healthStatus === 'checking' && 'text-yellow-400'
                )}
              >
                {healthStatus === 'ok' && '✓ 연결됨'}
                {healthStatus === 'error' && '✗ 연결 실패'}
                {healthStatus === 'unknown' && '확인되지 않음'}
                {healthStatus === 'checking' && '확인 중...'}
              </span>
            </div>
          </div>

          {/* Trace Toggle */}
          <div className="flex items-center justify-between py-3 border-t border-gray-700">
            <div>
              <div className="text-sm font-medium text-gray-300">Trace 모드</div>
              <div className="text-xs text-gray-500">
                요청에 X-Agent-Trace 헤더 추가
              </div>
            </div>
            <button
              type="button"
              role="switch"
              aria-label="Trace 모드"
              aria-checked={settings.trace}
              onClick={() => updateSettings({ trace: !settings.trace })}
              className={cn(
                'relative w-11 h-6 rounded-full transition-colors',
                settings.trace ? 'bg-teal-600' : 'bg-gray-600'
              )}
            >
              <span
                className={cn(
                  'absolute top-1 left-1 w-4 h-4 bg-white rounded-full transition-transform',
                  settings.trace && 'translate-x-5'
                )}
              />
            </button>
          </div>

          {/* Show Meta Toggle */}
          <div className="flex items-center justify-between py-3 border-t border-gray-700">
            <div>
              <div className="text-sm font-medium text-gray-300">메타데이터 표시</div>
              <div className="text-xs text-gray-500">
                task_route, query_type 등 응답 메타 표시
              </div>
            </div>
            <button
              type="button"
              role="switch"
              aria-label="메타데이터 표시"
              aria-checked={settings.showMeta}
              onClick={() => updateSettings({ showMeta: !settings.showMeta })}
              className={cn(
                'relative w-11 h-6 rounded-full transition-colors',
                settings.showMeta ? 'bg-teal-600' : 'bg-gray-600'
              )}
            >
              <span
                className={cn(
                  'absolute top-1 left-1 w-4 h-4 bg-white rounded-full transition-transform',
                  settings.showMeta && 'translate-x-5'
                )}
              />
            </button>
          </div>
        </div>

        {/* Footer */}
        <div className="px-6 py-4 border-t border-sidebar-border text-xs text-gray-500">
          <p>Finance Query Chat v1.0.0</p>
        </div>
      </div>
    </>
  );
}
