import { Link } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import {
  ArrowUpRight,
  Coins,
  GitBranch,
  Hand,
  Inbox,
  RefreshCw,
  Users,
} from 'lucide-react'
import { get } from '../api'
import type { AuditEntry, ChainInfo, OverviewData } from '../types'
import OrgMap from '../components/OrgMap'
import ApprovalCard from '../components/ApprovalCard'
import {
  Avatar,
  EmptyState,
  ErrorNote,
  PageHeader,
  SectionTitle,
  Spinner,
  StatusStamp,
  fmtCost,
  fmtTime,
  runIsActive,
  timeAgo,
} from '../components/ui'

function StatTile({
  label,
  value,
  sub,
  icon,
  to,
  accent = false,
}: {
  label: string
  value: string
  sub?: string
  icon: React.ReactNode
  to?: string
  accent?: boolean
}) {
  const inner = (
    <div className={`gh-card-soft h-full px-5 py-4 transition ${to ? 'hover:-translate-y-0.5 hover:shadow-[4px_4px_0_0_rgba(24,21,17,0.9)]' : ''}`}>
      <div className="flex items-center justify-between">
        <span className="eyebrow">{label}</span>
        <span className={`flex h-7 w-7 items-center justify-center rounded-lg border ${accent ? 'border-accent bg-accent text-white' : 'border-ink/20 bg-paper-deep text-ink'}`}>{icon}</span>
      </div>
      <div className="mt-3 font-display text-[34px] leading-none tracking-tight text-ink">{value}</div>
      {sub && <div className="mt-2 text-[12px] text-muted">{sub}</div>}
    </div>
  )
  return to ? (
    <Link to={to} className="block h-full">
      {inner}
    </Link>
  ) : (
    inner
  )
}

export default function Overview() {
  const q = useQuery({
    queryKey: ['overview'],
    queryFn: () => get<OverviewData>('/api/v1/overview'),
    refetchInterval: 3000,
  })
  const aq = useQuery({
    queryKey: ['audit', 'recent'],
    queryFn: () => get<{ entries: AuditEntry[]; chain: ChainInfo }>('/api/v1/audit', { limit: 7 }),
    refetchInterval: 5000,
  })

  if (q.isLoading) {
    return (
      <div className="flex items-center gap-2 py-16 text-muted">
        <Spinner /> Opening the office ledger…
      </div>
    )
  }
  if (q.error || !q.data) return <ErrorNote error={q.error || 'Failed to load overview'} />
  const d = q.data
  const t = d.totals
  const today = d.usage_today[0]?.cost_usd || 0
  const rootRuns = d.recent_runs.filter((r) => r.kind === 'root')
  const runs = (rootRuns.length ? rootRuns : d.recent_runs)
    .slice()
    .sort((a, b) => Number(runIsActive(b.status)) - Number(runIsActive(a.status)))
    .slice(0, 7)

  return (
    <div>
      <PageHeader
        eyebrow="Overview"
        title={
          <>
            The office <span className="display-italic text-accent">today.</span>
          </>
        }
        lede="Chartered agents, bounded delegation and every decision waiting for your seal — on one page, straight from the engine's ledger."
        actions={
          <>
            <button className="btn btn-ghost" onClick={() => { q.refetch(); aq.refetch() }} title="Refresh">
              <RefreshCw size={14} className={q.isFetching ? 'spin' : ''} /> Refresh
            </button>
            <Link to="/agents" className="btn btn-ink">
              <Users size={14} /> Agents
            </Link>
          </>
        }
      />

      <div className="grid gap-3.5 sm:grid-cols-2 xl:grid-cols-4">
        <StatTile label="Agents" icon={<Users size={14} />} value={String(t.agents)} sub={`${t.agents_active} active · ${t.agents - t.agents_active} paused`} to="/agents" />
        <StatTile label="Active runs" icon={<GitBranch size={14} />} value={String(t.runs_active)} sub={`${t.runs_total} total runs · ${t.sessions} assignments`} to="/runs" />
        <StatTile
          label="Awaiting your seal"
          icon={<Hand size={14} />}
          value={String(t.pending_approvals)}
          sub={t.pending_approvals ? 'Open approvals to approve or deny' : 'Nothing is blocked on a human'}
          to="/approvals"
          accent={t.pending_approvals > 0}
        />
        <StatTile label="Spend" icon={<Coins size={14} />} value={fmtCost(t.spend_usd)} sub={`${fmtCost(today, 4)} today · hard-capped per tree`} to="/ledger" />
      </div>

      <div className="mt-5 grid gap-5 xl:grid-cols-[1.05fr_0.95fr]">
        <section className="gh-card min-w-0 overflow-hidden px-5 py-5">
          <SectionTitle right={<Link to="/agents" className="gh-link text-[12px]">Full roster →</Link>}>Delegation map</SectionTitle>
          <OrgMap graph={d.org} />
        </section>

        <section className="gh-card min-w-0 overflow-hidden px-5 py-5">
          <SectionTitle right={<Link to="/runs" className="gh-link text-[12px]">All runs →</Link>}>Live &amp; recent runs</SectionTitle>
          {runs.length === 0 ? (
            <EmptyState icon={<GitBranch size={24} />} title="No runs yet" body="Assign work from an agent's page, or run `guild demo` for a guided three-agent review." />
          ) : (
            <div className="space-y-1.5">
              {runs.map((r) => (
                <Link key={r.id} to={`/runs/${r.id}`} className="group flex items-start gap-3 rounded-xl border border-transparent px-2.5 py-2.5 transition hover:border-line hover:bg-paper-deep/40">
                  <Avatar name={r.agent_name || 'agent'} size={32} />
                  <div className="min-w-0 flex-1">
                    <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
                      <span className="mono text-[12px] font-semibold text-ink">{r.agent_name}</span>
                      <StatusStamp status={r.status} />
                      <span className="ml-auto font-mono text-[10.5px] text-muted" title={fmtTime(r.created_at)}>
                        {fmtCost(r.cost_usd, 4)} · {timeAgo(r.created_at)}
                      </span>
                    </div>
                    <div className="mt-1 line-clamp-2 text-[12.5px] leading-snug text-ink-soft">{r.goal}</div>
                  </div>
                  <ArrowUpRight size={14} className="mt-1 shrink-0 text-faint transition group-hover:text-accent" />
                </Link>
              ))}
            </div>
          )}
        </section>
      </div>

      <div className="mt-5 grid gap-5 xl:grid-cols-[1.05fr_0.95fr]">
        <section className="gh-card min-w-0 overflow-hidden px-5 py-5">
          <SectionTitle right={<Link to="/approvals" className="gh-link text-[12px]">Open inbox →</Link>}>
            <span className="inline-flex items-center gap-1.5"><Inbox size={12} /> Needs your seal</span>
          </SectionTitle>
          {d.pending_approvals.length === 0 ? (
            <div className="flex items-center justify-between gap-3 rounded-xl border border-dashed border-line-strong px-4 py-5">
              <div>
                <div className="font-display text-[18px] text-ink">The desk is clear.</div>
                <div className="mt-1 text-[12.5px] text-muted">Sensitive reads and any agent-blocking request will appear here.</div>
              </div>
              <span className="stamp" style={{ color: '#2b6a4b', borderColor: '#2b6a4b' }}>All clear</span>
            </div>
          ) : (
            <div className="space-y-3">
              {d.pending_approvals.slice(0, 2).map((a) => (
                <ApprovalCard key={a.id} approval={a} />
              ))}
              {d.pending_approvals.length > 2 && (
                <Link to="/approvals" className="block text-center text-[12.5px] text-muted hover:text-ink">
                  +{d.pending_approvals.length - 2} more waiting in the inbox →
                </Link>
              )}
            </div>
          )}
        </section>

        <section className="gh-card min-w-0 overflow-hidden px-5 py-5">
          <SectionTitle
            right={
              aq.data ? (
                <span className="stamp stamp-straight" style={{ color: aq.data.chain.ok ? '#2b6a4b' : '#b1351b', borderColor: aq.data.chain.ok ? '#2b6a4b' : '#b1351b' }}>
                  {aq.data.chain.ok ? 'chain valid' : 'chain broken'} · {aq.data.chain.checked}
                </span>
              ) : null
            }
          >
            Recent receipts
          </SectionTitle>
          {aq.isLoading ? (
            <div className="flex items-center gap-2 py-6 text-[13px] text-muted"><Spinner /> Loading audit…</div>
          ) : aq.data ? (
            <div>
              {aq.data.entries.map((e) => (
                <div key={e.seq} className="flex items-start gap-3 border-b border-line/70 py-2 last:border-0">
                  <span className="mt-0.5 w-8 shrink-0 font-mono text-[10.5px] text-faint">#{e.seq}</span>
                  <div className="min-w-0 flex-1">
                    <div className="flex flex-wrap items-baseline gap-x-2">
                      <span className="mono text-[12px] font-medium text-ink">{e.action}</span>
                      <span className="font-mono text-[10.5px] text-muted">{e.actor}</span>
                    </div>
                    {e.subject_id && <div className="truncate font-mono text-[10.5px] text-faint">{e.subject_type}:{e.subject_id}</div>}
                  </div>
                  <span className="shrink-0 font-mono text-[10.5px] text-muted" title={fmtTime(e.ts)}>{timeAgo(e.ts)}</span>
                </div>
              ))}
              <div className="mt-3 flex items-center justify-between">
                <span className="text-[12px] text-muted">Every action is hash-chained to the previous one.</span>
                <Link to="/ledger" className="gh-link text-[12px]">Open ledger →</Link>
              </div>
            </div>
          ) : (
            <ErrorNote error={aq.error} />
          )}
        </section>
      </div>
    </div>
  )
}
