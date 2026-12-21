import { useState } from 'react'
import { Link } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import { GitBranch, RefreshCw } from 'lucide-react'
import { get } from '../api'
import type { Agent, RunSummary } from '../types'
import {
  Avatar,
  EmptyState,
  ErrorNote,
  PageHeader,
  Spinner,
  StatusStamp,
  fmtCost,
  runIsActive,
  timeAgo,
} from '../components/ui'

const STATUS_OPTIONS = ['', 'queued', 'running', 'waiting_approval', 'waiting_children', 'completed', 'partial', 'failed', 'cancelled']

export default function Runs() {
  const [status, setStatus] = useState('')
  const [agent, setAgent] = useState('')
  const q = useQuery({
    queryKey: ['runs', status, agent],
    queryFn: () => get<{ runs: RunSummary[] }>('/api/v1/runs', { limit: 100, status: status || undefined, agent_id: agent || undefined }),
    refetchInterval: 4000,
  })
  const agentsQ = useQuery({ queryKey: ['agents'], queryFn: () => get<{ agents: Agent[] }>('/api/v1/agents') })
  const runs = q.data?.runs || []
  const active = runs.filter((r) => runIsActive(r.status)).length

  return (
    <div>
      <PageHeader
        eyebrow="Runs"
        title={
          <>
            Every assignment, <span className="display-italic text-accent">with receipts.</span>
          </>
        }
        lede="A run is one unit of accountable work: a root assignment plus any children it delegates to. Open one to watch the tree, the timeline, the spend and the evidence."
        actions={
          <button className="btn btn-ghost" onClick={() => q.refetch()}>
            <RefreshCw size={14} className={q.isFetching ? 'spin' : ''} /> Refresh
          </button>
        }
      />

      <div className="mb-4 flex flex-wrap items-center gap-2.5">
        <div>
          <label className="field-label" htmlFor="runs-status">Status</label>
          <select id="runs-status" className="select !w-[190px]" value={status} onChange={(e) => setStatus(e.target.value)}>
            {STATUS_OPTIONS.map((s) => (
              <option key={s} value={s}>
                {s ? s.replace('_', ' ') : 'Any status'}
              </option>
            ))}
          </select>
        </div>
        <div>
          <label className="field-label" htmlFor="runs-agent">Agent</label>
          <select id="runs-agent" className="select !w-[190px]" value={agent} onChange={(e) => setAgent(e.target.value)}>
            <option value="">Any agent</option>
            {(agentsQ.data?.agents || []).map((a) => (
              <option key={a.id} value={a.id}>
                {a.name}
              </option>
            ))}
          </select>
        </div>
        <div className="ml-auto pt-5 font-mono text-[11px] text-muted">
          {runs.length} run{runs.length === 1 ? '' : 's'} shown · {active} active
        </div>
      </div>

      {q.isLoading ? (
        <div className="flex items-center gap-2 py-12 text-muted"><Spinner /> Loading runs…</div>
      ) : q.error ? (
        <ErrorNote error={q.error} />
      ) : runs.length === 0 ? (
        <EmptyState
          icon={<GitBranch size={26} />}
          title="No runs match"
          body={status || agent ? 'Try clearing the filters.' : 'Assign work from an agent page to start the first run.'}
          action={status || agent ? <button className="btn" onClick={() => { setStatus(''); setAgent('') }}>Clear filters</button> : undefined}
        />
      ) : (
        <div className="gh-card-soft overflow-hidden">
          <div className="hidden grid-cols-[130px_150px_1fr_100px_70px_92px] gap-3 border-b border-ink/15 bg-paper-deep/50 px-4 py-2.5 md:grid">
            {['Status', 'Agent', 'Assignment', 'Spend', 'Turns', 'When'].map((h) => (
              <span key={h} className="eyebrow !text-[9.5px]">{h}</span>
            ))}
          </div>
          <div>
            {runs.map((r) => (
              <Link
                key={r.id}
                to={`/runs/${r.id}`}
                className="grid grid-cols-1 gap-2 border-b border-line/70 px-4 py-3 transition last:border-0 hover:bg-paper-deep/40 md:grid-cols-[130px_150px_1fr_100px_70px_92px] md:items-center md:gap-3"
              >
                <div className="flex items-center gap-2">
                  <StatusStamp status={r.status} />
                </div>
                <div className="flex items-center gap-2">
                  <Avatar name={r.agent_name || 'agent'} size={24} />
                  <span className="mono truncate text-[12px] font-medium text-ink">{r.agent_name}</span>
                </div>
                <div className="min-w-0">
                  <div className="line-clamp-1 text-[13px] text-ink">{r.goal}</div>
                  <div className="mt-0.5 font-mono text-[10px] text-faint">
                    {r.kind === 'root' ? 'root' : `delegated · depth ${r.depth}`} · {r.id}
                  </div>
                </div>
                <div className="font-mono text-[12px] text-ink-soft">{fmtCost(r.cost_usd, 4)}</div>
                <div className="font-mono text-[12px] text-muted">{r.turns}</div>
                <div className="font-mono text-[11px] text-muted" title={r.created_at}>{timeAgo(r.created_at)}</div>
              </Link>
            ))}
          </div>
        </div>
      )}
    </div>
  )
}
