import { create } from 'zustand';
import { persist } from 'zustand/middleware';
import { ChatStore, Conversation, Message, Settings } from '../types';
import { generateId } from '../utils/helpers';

const DEFAULT_SETTINGS: Settings = {
  apiBaseUrl: (import.meta.env.VITE_API_BASE_URL ?? '').trim(),
  trace: false,
  showMeta: true,
};

const MAX_CONVERSATIONS = 50;

export const useChatStore = create<ChatStore>()(
  persist(
    (set, get) => ({
      // Initial state
      conversations: [],
      currentConversationId: null,
      settings: DEFAULT_SETTINGS,
      isSidebarOpen: true,
      isSettingsOpen: false,
      isLoading: false,
      abortController: null,

      // Conversation actions
      createConversation: () => {
        const id = generateId();
        const newConversation: Conversation = {
          id,
          title: '새 대화',
          messages: [],
          createdAt: Date.now(),
          updatedAt: Date.now(),
        };

        set((state) => {
          const updated = [newConversation, ...state.conversations];
          // Limit to MAX_CONVERSATIONS
          if (updated.length > MAX_CONVERSATIONS) {
            updated.pop();
          }
          return {
            conversations: updated,
            currentConversationId: id,
          };
        });

        return id;
      },

      deleteConversation: (id) => {
        set((state) => {
          const filtered = state.conversations.filter((c) => c.id !== id);
          let newCurrentId = state.currentConversationId;

          if (state.currentConversationId === id) {
            newCurrentId = filtered.length > 0 ? filtered[0].id : null;
          }

          return {
            conversations: filtered,
            currentConversationId: newCurrentId,
          };
        });
      },

      selectConversation: (id) => {
        set({ currentConversationId: id });
      },

      // Message actions
      addMessage: (conversationId, message) => {
        const messageId = generateId();
        const fullMessage: Message = {
          ...message,
          id: messageId,
          timestamp: Date.now(),
        };

        set((state) => {
          const conversations = state.conversations.map((conv) => {
            if (conv.id === conversationId) {
              // Update title if this is the first user message
              let title = conv.title;
              if (conv.messages.length === 0 && message.role === 'user') {
                title = message.content.trim().substring(0, 30);
                if (message.content.length > 30) title += '...';
              }

              return {
                ...conv,
                title,
                messages: [...conv.messages, fullMessage],
                updatedAt: Date.now(),
              };
            }
            return conv;
          });

          // Move updated conversation to top
          const updated = conversations.sort((a, b) => b.updatedAt - a.updatedAt);

          return { conversations: updated };
        });

        return messageId;
      },

      updateMessage: (conversationId, messageId, updates) => {
        set((state) => {
          const conversations = state.conversations.map((conv) => {
            if (conv.id === conversationId) {
              return {
                ...conv,
                messages: conv.messages.map((msg) =>
                  msg.id === messageId ? { ...msg, ...updates } : msg
                ),
                updatedAt: Date.now(),
              };
            }
            return conv;
          });

          return { conversations };
        });
      },

      // Settings actions
      updateSettings: (settings) => {
        set((state) => ({
          settings: { ...state.settings, ...settings },
        }));
      },

      // UI actions
      toggleSidebar: () => {
        set((state) => ({ isSidebarOpen: !state.isSidebarOpen }));
      },

      toggleSettings: () => {
        set((state) => ({ isSettingsOpen: !state.isSettingsOpen }));
      },

      setLoading: (loading) => {
        set({ isLoading: loading });
      },

      setAbortController: (controller) => {
        set({ abortController: controller });
      },

      // Computed
      getCurrentConversation: () => {
        const state = get();
        if (!state.currentConversationId) return null;
        return state.conversations.find((c) => c.id === state.currentConversationId) || null;
      },
    }),
    {
      name: 'finance-chat-store',
      partialize: (state) => ({
        conversations: state.conversations,
        currentConversationId: state.currentConversationId,
        settings: state.settings,
      }),
    }
  )
);
