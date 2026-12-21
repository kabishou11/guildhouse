import { useEffect, useState } from 'react'
import { Link, NavLink, Navigate, Route, Routes } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import {
  BookOpen,
  GitBranch,
  Inbox,
  KeyRound,
  LayoutDashboard,
  ListTodo,
  Lock,
  Network,
  MessageSquare,
  Search as SearchIcon,
  Timer,
  Users,
} from 'lucide-react'
import { clearToken, get, getToken } from './api'
import type { Approval } from './types'
import { Logo } from './components/ui'
import Login from './pages/Login'
import Overview from './pages/Overview'
import Agents from './pages/Agents'
import AgentDetail from './pages/AgentDetail'
import Runs from './pages/Runs'
import RunDetail from './pages/RunDetail'
import Approvals from './pages/Approvals'
import Ledger from './pages/Ledger'
import Search from './pages/Search'
import Team from './pages/Team'
import Topics from './pages/Topics'
import TopicDetail from './pages/TopicDetail'
import Automations from './pages/Automations'
import Channels from './pages/Channels'
import Gateway from './pages/Gateway'

const NAV = [
  { to: '/', label: 'Overview', icon: LayoutDashboard, end: true },
  { to: '/agents', label: 'Agents', icon: Users },
  { to: '/team', label: 'Team', icon: Network },
  { to: '/topics', label: 'Topics', icon: ListTodo },
  { to: '/runs', label: 'Runs', icon: GitBranch },
  { to: '/approvals', label: 'Approvals', icon: Inbox, badge: true },
  { to: '/automations', label: 'Automations', icon: Timer },
  { to: '/channels', label: 'Channels', icon: MessageSquare },
  { to: '/gateway', label: 'Gateway', icon: KeyRound },
  { to: '/ledger', label: 'Ledger', icon: BookOpen },
  { to: '/search', label: 'Search', icon: SearchIcon },
]

function NavItems({ onNavigate }: { onNavigate?: () => void }) {
  const approvals = useQuery({
    queryKey: ['approvals', 'pending', 'nav'],
    queryFn: () => get<{ approvals: Approval[] }>('/api/v1/approvals', { status: 'pending', limit: 50 }),
    refetchInterval: 4000,
  })
  const pending = approvals.data?.approvals.length || 0
  return (
    <>
      {NAV.map(({ to, label, icon: Icon, end, badge }) => (
        <NavLink
          key={to}
          to={to}
          end={end as boolean | undefined}
          onClick={onNavigate}
          className={({ isActive }) =>
            `group flex items-center gap-2.5 rounded-lg px-3 py-2 text-[13.5px] font-medium transition ${
              isActive ? 'bg-ink text-paper shadow-[2px_2px_0_0_rgba(213,71,42,0.9)]' : 'text-ink-soft hover:bg-ink/6 hover:text-ink'
            }`
          }
        >
          <Icon size={16} strokeWidth={2} />
          <span>{label}</span>
          {badge && pending > 0 && (
            <span className="ml-auto inline-flex min-w-[20px] items-center justify-center rounded-full bg-accent px-1.5 py-0.5 font-mono text-[10px] font-semibold text-white">
              {pending}
            </span>
          )}
        </NavLink>
      ))}
    </>
  )
}

function Layout({ onLogout, children }: { onLogout: () => void; children: React.ReactNode }) {
  return (
    <div className="paper-bg min-h-screen">
      {/* desktop sidebar */}
      <aside className="fixed inset-y-0 left-0 z-40 hidden w-[248px] flex-col border-r border-ink/15 bg-[#f6f0e4]/92 px-4 py-5 backdrop-blur lg:flex">
        <Link to="/" className="mb-7 flex items-center gap-2.5 px-1.5">
          <Logo size={36} />
          <div className="leading-tight">
            <div className="display text-[21px] text-ink">Guildhouse</div>
            <div className="eyebrow !text-[9px]">governed agent office</div>
          </div>
        </Link>
        <div className="mb-2 px-3 eyebrow">The office</div>
        <nav className="flex flex-col gap-1">
          <NavItems />
        </nav>
        <div className="mt-6 rounded-xl border border-ink/15 bg-card/70 px-3.5 py-3">
          <div className="eyebrow mb-1.5">Operating rule</div>
          <p className="text-[12px] leading-relaxed text-ink-soft">
            Children see only their brief. Sensitive reads wait for your seal. Model calls never silently retry.
          </p>
        </div>
        <div className="mt-auto space-y-2 pt-5">
          <button className="btn btn-ghost w-full !justify-start text-[12.5px]" onClick={onLogout}>
            <Lock size={14} /> Lock office
          </button>
          <div className="flex items-center justify-between px-2 font-mono text-[10px] text-faint">
            <span>v0.2.0 · MITNC-1.0</span>
            <a className="gh-link !text-faint" href="https://github.com/kabishou11/guildhouse" target="_blank" rel="noreferrer">
              source
            </a>
          </div>
        </div>
      </aside>

      {/* mobile header */}
      <div className="sticky top-0 z-40 border-b border-ink/12 bg-[#f6f0e4]/95 backdrop-blur lg:hidden">
        <div className="flex items-center justify-between px-4 py-2.5">
          <Link to="/" className="flex items-center gap-2">
            <Logo size={28} />
            <span className="display text-[18px]">Guildhouse</span>
          </Link>
          <button className="btn btn-ghost btn-sm" onClick={onLogout}>
            <Lock size={13} /> Lock
          </button>
        </div>
        <nav className="scroll-thin flex gap-1 overflow-x-auto px-3 pb-2">
          <NavItems />
        </nav>
      </div>

      <main className="lg:pl-[248px]">
        <div className="fade-up mx-auto w-full max-w-[1280px] px-4 py-6 sm:px-7 lg:px-9 lg:py-9">{children}</div>
      </main>
    </div>
  )
}

export default function App() {
  const [authed, setAuthed] = useState(() => Boolean(getToken()))
  useEffect(() => {
    const onUnauthorized = () => setAuthed(false)
    window.addEventListener('gh:unauthorized', onUnauthorized)
    return () => window.removeEventListener('gh:unauthorized', onUnauthorized)
  }, [])
  if (!authed) return <Login onAuthed={() => setAuthed(true)} />
  return (
    <Layout
      onLogout={() => {
        clearToken()
        setAuthed(false)
      }}
    >
      <Routes>
        <Route path="/" element={<Overview />} />
        <Route path="/agents" element={<Agents />} />
        <Route path="/agents/:name" element={<AgentDetail />} />
        <Route path="/team" element={<Team />} />
        <Route path="/topics" element={<Topics />} />
        <Route path="/topics/:id" element={<TopicDetail />} />
        <Route path="/runs" element={<Runs />} />
        <Route path="/runs/:id" element={<RunDetail />} />
        <Route path="/approvals" element={<Approvals />} />
        <Route path="/automations" element={<Automations />} />
        <Route path="/channels" element={<Channels />} />
        <Route path="/gateway" element={<Gateway />} />
        <Route path="/ledger" element={<Ledger />} />
        <Route path="/search" element={<Search />} />
        <Route path="*" element={<Navigate to="/" replace />} />
      </Routes>
    </Layout>
  )
}
