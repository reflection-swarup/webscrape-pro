import { NavLink, Navigate, Route, Routes } from 'react-router-dom'

import ApiKeyBar from './components/ApiKeyBar'
import HistoryPage from './pages/HistoryPage'
import JobDetailPage from './pages/JobDetailPage'
import NewJobPage from './pages/NewJobPage'

export default function App() {
  return (
    <div className="app">
      <header className="topbar">
        <NavLink to="/" className="brand">
          <span className="brand-mark" aria-hidden="true">
            &#9670;
          </span>
          WebScrape&nbsp;Pro
          <span className="tagline">Automated Web Data Extraction</span>
        </NavLink>
        <nav className="nav">
          <NavLink to="/" end>
            New job
          </NavLink>
          <NavLink to="/history">History</NavLink>
          <ApiKeyBar />
        </nav>
      </header>

      <main>
        <Routes>
          <Route path="/" element={<NewJobPage />} />
          <Route path="/jobs/:jobId" element={<JobDetailPage />} />
          <Route path="/history" element={<HistoryPage />} />
          <Route path="*" element={<Navigate to="/" replace />} />
        </Routes>
      </main>

      <footer className="footer-note">
        Only scrape sites where automated access is permitted. This tool checks
        robots.txt, refuses private network targets and enforces per-job limits.
      </footer>
    </div>
  )
}
