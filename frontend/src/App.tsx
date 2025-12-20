import { Sidebar } from './components/Sidebar';
import { ChatArea } from './components/ChatArea';
import { SettingsPanel } from './components/SettingsPanel';

function App() {
  return (
    <div className="h-screen flex bg-chat-bg text-gray-100 overflow-hidden">
      {/* Sidebar */}
      <Sidebar />

      {/* Main content */}
      <main className="flex-1 flex flex-col min-w-0 transition-all duration-300 md:ml-0">
        <ChatArea />
      </main>

      {/* Settings Panel */}
      <SettingsPanel />
    </div>
  );
}

export default App;
