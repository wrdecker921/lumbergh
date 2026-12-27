import { Routes, Route } from 'react-router-dom'
import { useAuth } from './hooks/useAuth'
import Dashboard from './pages/Dashboard'
import LoginPage from './pages/LoginPage'
import SessionDetail from './pages/SessionDetail'
import TerminalWindow from './pages/TerminalWindow'
import PWAUpdatePrompt from './components/PWAUpdatePrompt'
import SelfUpdateNotice from './components/SelfUpdateNotice'
import ShipWatchNotice from './components/ShipWatchNotice'
import AttentionNotifier from './components/AttentionNotifier'
import ErrorBoundary from './components/ErrorBoundary'
import GripesPanel from './components/GripesPanel'
import { GripesProvider } from './hooks/useGripes'
import ToastProvider from './components/ui/ToastProvider'
import Toaster from './components/ui/Toaster'
import DevMemoryReadout from './components/DevMemoryReadout'
import BackendBanner from './components/BackendBanner'

function App() {
  const { loading, authenticated } = useAuth()

  if (loading) return null
  if (!authenticated) return <LoginPage />

  return (
    <ToastProvider>
      <GripesProvider>
        <div className="h-full flex flex-col">
          <BackendBanner />
          <div className="relative flex-1 min-h-0">
            <ErrorBoundary label="Lumbergh">
              <Routes>
                <Route path="/" element={<Dashboard />} />
                <Route path="/session/:name" element={<SessionDetail />} />
                <Route path="/session/:name/term" element={<TerminalWindow />} />
              </Routes>
            </ErrorBoundary>
            <ErrorBoundary label="Gripes">
              <GripesPanel />
            </ErrorBoundary>
          </div>
        </div>
        <PWAUpdatePrompt />
        <SelfUpdateNotice />
        <ShipWatchNotice />
        <AttentionNotifier />
        <Toaster />
        {import.meta.env.DEV && <DevMemoryReadout />}
      </GripesProvider>
    </ToastProvider>
  )
}

export default App
