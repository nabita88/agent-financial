// Message types
export interface Message {
  id: string;
  role: 'user' | 'assistant';
  content: string;
  timestamp: number;
  meta?: MessageMeta;
  error?: string;
  isLoading?: boolean;
}

export interface MessageMeta {
  task_route?: string;
  query_type?: string;
  used_agent_query?: boolean;
  drift_detected?: boolean;
  agent_query?: string;
}

// Conversation/Thread types
export interface Conversation {
  id: string;
  title: string;
  messages: Message[];
  createdAt: number;
  updatedAt: number;
}

// API types
export interface QueryRequest {
  user_id: string;
  original_query: string;
  locale?: string;
}

export interface QueryResponse {
  answer?: string;
  result?: string;
  generated_answer?: string;
  original_query?: string;
  agent_query?: string;
  query_type?: string;
  task_route?: string;
  used_agent_query?: boolean;
  drift_detected?: boolean;
  drift_reasons?: string[];
  error?: string;
  detail?: string;
}

// Settings types
export interface Settings {
  apiBaseUrl: string;
  trace: boolean;
  showMeta: boolean;
}

// Store types
export interface ChatStore {
  // Conversations
  conversations: Conversation[];
  currentConversationId: string | null;

  // Settings
  settings: Settings;

  // UI state
  isSidebarOpen: boolean;
  isSettingsOpen: boolean;
  isLoading: boolean;
  abortController: AbortController | null;

  // Actions
  createConversation: () => string;
  deleteConversation: (id: string) => void;
  selectConversation: (id: string) => void;

  addMessage: (conversationId: string, message: Omit<Message, 'id' | 'timestamp'>) => string;
  updateMessage: (conversationId: string, messageId: string, updates: Partial<Message>) => void;

  updateSettings: (settings: Partial<Settings>) => void;

  toggleSidebar: () => void;
  toggleSettings: () => void;

  setLoading: (loading: boolean) => void;
  setAbortController: (controller: AbortController | null) => void;

  // Computed
  getCurrentConversation: () => Conversation | null;
}
