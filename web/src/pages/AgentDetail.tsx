import { useEffect, useState } from 'react'
import type { FormEvent, KeyboardEvent } from 'react'
import { Link, useNavigate, useParams } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  ArrowLeft,
  ArrowRight,
  BookOpen,
  Coins,
  GitBranch,
  MessageSquare,
  Pause,
  Pencil,
  Play,
  Send,
  ShieldCheck,
  Wrench,
} from 'lucide-react'
import { get, patch, post } from '../api'
import type { Agent, AgentDetail as AgentDetailType, ConfigInfo } from '../types'
import CharterForm, { fieldsFromCharter } from '../components/CharterForm'
import {
  Avatar,
  EmptyState,
  ErrorNote,
  Spinner,
  StatusStamp,
  fmtCost,
  fmtTime,
  shortId,
  timeAgo,
} from '../components/ui'

function DataRow({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="grid grid-cols-[92px_1fr] gap-3 border-t border-line/70 py-2.5 first:border-0 first:pt-0">
      <div className="eyebrow pt-0.5 !text-[9.5px]">{label}</div>
      <div className="min-w-0 text-[13px] leading-relaxed text-ink-soft">{children}</div>
    </div>
  )
}

export default function AgentDetail() {
  const { name = '' } = useParams()
  const navigate = useNavigate()
  const qc = useQueryClient()
  const [goal, setGoal] = useState('')
  const [budget, setBudget] = useState('')
  const [showAmend, setShowAmend] = useState(false)
  const [goalError, setGoalError] = useState('')

  const q = useQuery({ queryKey: ['agent', name], queryFn: () => get<AgentDetailType>(`/api/v1/agents/${name}`), refetchInterval: 4000 })
  const listQ = useQuery({ queryKey: ['agents'], queryFn: () => get<{ agents: Agent[] }>('/api/v1/agents') })
  const cfg = useQuery({ queryKey: ['config'], queryFn: () => get<ConfigInfo>('/api/v1/config'), staleTime: 60000 })

  const invalidateAll = (agentName: string) => {
    qc.invalidateQueries({ queryKey: ['agent', agentName] })
    qc.invalidateQueries({ queryKey: ['agents'] })
    qc.invalidateQueries({ queryKey: ['overview'] })
    qc.invalidateQueries({ queryKey: ['org'] })
  }

  const assign = useMutation({
    mutationFn: (payload: { goal: string; budget_usd?: number }) => post<{ run_id: string; session_id: string }>(`/api/v1/agents/${name}/assign`, payload),
    onSuccess: (res) => {
      setGoal('')
      setBudget('')
      invalidateAll(name)
      navigate(`/runs/${res.run_id}`)
    },
  })

  const toggleStatus = useMutation({
    mutationFn: (status: 'active' | 'paused') => patch<AgentDetailType>(`/api/v1/agents/${name}`, { status }),
    onSuccess: () => invalidateAll(name),
  })

  const amend = useMutation({
    mutationFn: (charter: Record<string, unknown>) => post<AgentDetailType>(`/api/v1/agents/${name}/charters`, charter),
    onSuccess: () => {
      setShowAmend(false)
      invalidateAll(name)
    },
  })

  useEffect(() => {
    setShowAmend(false)
    setGoal('')
    setGoalError('')
    assign.reset()
    amend.reset()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [name])

  if (q.isLoading) {
    return (
      <div className="flex items-center gap-2 py-16 text-muted">
        <Spinner /> Opening the agent file…
      </div>
    )
  }
  if (q.error || !q.data) {
    return (
      <div>
        <Link to="/agents" className="gh-link text-[13px]">← Back to roster</Link>
        <div className="mt-4"><ErrorNote error={q.error || 'Agent not found'} /></div>
      </div>
    )
  }
  const a = q.data
  const c = a.charter
  const agentNames = (listQ.data?.agents || []).map((x) => x.name)
  const modelOptions = Array.from(new Set((cfg.data?.providers || []).flatMap((p) => p.models)))

  const submitAssign = (e?: FormEvent) => {
    e?.preventDefault()
    const text = goal.trim()
    if (text.length < 8) {
      setGoalError('Give the agent a clear assignment of at least 8 characters.')
      return
    }
    setGoalError('')
    const payload: { goal: string; budget_usd?: number } = { goal: text }
    if (budget.trim() !== '') {
      const b = Number(budget)
      if (!Number.isFinite(b) || b <= 0) {
        setGoalError('Budget must be a positive number (or leave it empty for the charter cap).')
        return
      }
      payload.budget_usd = b
    }
    assign.mutate(payload)
  }

  const onKeyDown = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if ((e.metaKey || e.ctrlKey) && e.key === 'Enter') submitAssign()
  }

  return (
    <div>
      <Link to="/agents" className="gh-link inline-flex items-center gap-1.5 text-[12.5px]">
        <ArrowLeft size={13} /> Roster
      </Link>

      <div className="mt-4 mb-6 flex flex-col gap-4 sm:flex-row sm:items-start sm:justify-between">
        <div className="flex items-start gap-4">
          <Avatar name={a.name} size={52} title={a.title} />
          <div>
            <div className="flex flex-wrap items-center gap-x-3 gap-y-1.5">
              <h1 className="mono text-[26px] font-semibold leading-none tracking-tight text-ink">{a.name}</h1>
              <StatusStamp status={a.status} />
              <span className="tag">charter v{a.version}</span>
            </div>
            <div className="mt-1.5 font-display text-[19px] leading-snug text-ink-soft">{a.title}</div>
          </div>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <button className="btn" onClick={() => setShowAmend((v) => !v)}>
            <Pencil size={13} /> {showAmend ? 'Close editor' : 'Amend charter'}
          </button>
          <button
            className="btn"
            disabled={toggleStatus.isPending}
            onClick={() => toggleStatus.mutate(a.status === 'active' ? 'paused' : 'active')}
          >
            {a.status === 'active' ? <Pause size={13} /> : <Play size={13} />}
            {a.status === 'active' ? 'Pause' : 'Resume'}
          </button>
        </div>
      </div>

      {toggleStatus.error && <div className="mb-4"><ErrorNote error={toggleStatus.error} /></div>}
      {a.status === 'paused' && (
        <div className="mb-5 rounded-lg border border-amber/50 bg-amber/8 px-4 py-2.5 text-[13px] text-ink-soft">
          This agent is paused. New assignments are refused and queued messages wait until you resume it.
        </div>
      )}

      {showAmend && (
        <section className="gh-card fade-up mb-6 px-5 py-5 sm:px-6">
          <div className="mb-4">
            <div className="eyebrow mb-1">Amend the charter</div>
            <h2 className="font-display text-[22px] text-ink">Publish charter v{a.version + 1}</h2>
            <p className="mt-1 text-[12.5px] text-muted">
              Published charters are immutable. Runs already in flight stay on v{a.version}; new assignments use the new version.
            </p>
          </div>
          <CharterForm
            initial={fieldsFromCharter(c)}
            currentName={a.name}
            agentNames={agentNames}
            modelOptions={modelOptions}
            submitLabel={`Publish v${a.version + 1}`}
            submitting={amend.isPending}
            error={amend.error}
            onCancel={() => setShowAmend(false)}
            onSubmit={(charter) => amend.mutate(charter)}
          />
        </section>
      )}

      <div className="grid gap-5 xl:grid-cols-[1.12fr_0.88fr]">
        <div className="space-y-5">
          {/* assign */}
          <section className="gh-card px-5 py-5">
            <div className="mb-3 flex items-center justify-between">
              <div className="eyebrow flex items-center gap-2 !text-ink"><Send size={13} /> Assign work</div>
              <span className="font-mono text-[10.5px] text-faint">⌘/Ctrl + Enter to send</span>
            </div>
            <form onSubmit={submitAssign}>
              <textarea
                className="textarea"
                rows={4}
                placeholder={`What should ${a.name} own next? Be specific: goal, scope, what good looks like.`}
                value={goal}
                onChange={(e) => setGoal(e.target.value)}
                onKeyDown={onKeyDown}
                disabled={a.status === 'paused'}
              />
              <div className="mt-3 flex flex-col gap-2.5 sm:flex-row sm:items-center">
                <div className="flex items-center gap-2">
                  <label htmlFor="assign-budget" className="field-label !mb-0 whitespace-nowrap">Tree budget</label>
                  <div className="relative w-[128px]">
                    <span className="pointer-events-none absolute left-2.5 top-1/2 -translate-y-1/2 font-mono text-[12px] text-muted">$</span>
                    <input
                      id="assign-budget"
                      className="input mono !py-1.5 !pl-6 !text-[12.5px]"
                      inputMode="decimal"
                      placeholder={(c.budget.max_cost_usd ?? 2).toString()}
                      value={budget}
                      onChange={(e) => setBudget(e.target.value)}
                    />
                  </div>
                  <span className="hidden text-[11.5px] text-muted sm:inline">default {fmtCost(c.budget.max_cost_usd, 2)} cap</span>
                </div>
                <button type="submit" className="btn btn-accent sm:ml-auto" disabled={assign.isPending || a.status === 'paused'}>
                  {assign.isPending ? <Spinner size={14} /> : <ArrowRight size={15} />} Assign to {a.name}
                </button>
              </div>
            </form>
            {(goalError || assign.error) && <div className="mt-3"><ErrorNote error={goalError || assign.error} /></div>}
            <p className="mt-3 text-[12px] leading-relaxed text-muted">
              Creates a fresh session under a hard tree cap. The agent works read-only; it can delegate within its charter and must come to you for sensitive files.
            </p>
          </section>

          {/* recent runs */}
          <section className="gh-card px-5 py-5">
            <div className="mb-3 flex items-center justify-between">
              <div className="eyebrow flex items-center gap-2 !text-ink"><GitBranch size={13} /> Recent runs of this agent</div>
              <Link to="/runs" className="gh-link text-[12px]">All runs →</Link>
            </div>
            {a.recent_runs.length === 0 ? (
              <EmptyState title="No assignments yet" body={`Send ${a.name} its first piece of work above.`} />
            ) : (
              <div className="space-y-1">
                {a.recent_runs.map((r) => (
                  <Link key={r.id} to={`/runs/${r.id}`} className="flex items-start gap-3 rounded-lg px-2.5 py-2.5 transition hover:bg-paper-deep/50">
                    <StatusStamp status={r.status} />
                    <div className="min-w-0 flex-1">
                      <div className="line-clamp-2 text-[13px] leading-snug text-ink">{r.goal}</div>
                      <div className="mt-1 font-mono text-[10.5px] text-muted">
                        {shortId(r.id)} · {r.turns} turns · {fmtCost(r.cost_usd, 4)} · {timeAgo(r.created_at)}
                      </div>
                    </div>
                  </Link>
                ))}
              </div>
            )}
          </section>

          {/* messages */}
          <section className="gh-card px-5 py-5">
            <div className="eyebrow mb-3 flex items-center gap-2 !text-ink"><MessageSquare size={13} /> Durable message history</div>
            {a.recent_messages.length === 0 ? (
              <div className="rounded-lg border border-dashed border-line-strong px-4 py-5 text-center text-[12.5px] text-muted">No messages yet.</div>
            ) : (
              <div className="space-y-2.5">
                {a.recent_messages.slice(0, 14).map((m) => {
                  const from = m.sender_kind === 'human' ? 'Owner' : m.sender_kind === 'system' ? 'System' : m.sender_agent_id === a.id ? a.name : 'Teammate'
                  return (
                    <div key={m.id} className={`rounded-xl border px-3.5 py-3 ${m.reply_to ? 'border-line bg-card-dim' : 'border-line bg-paper-deep/35'}`}>
                      <div className="flex flex-wrap items-center gap-2 font-mono text-[10.5px] text-muted">
                        <span className="font-semibold text-ink">{from}</span>
                        <span>→ {a.name}</span>
                        {m.subject && <span className="text-ink-soft">· {m.subject}</span>}
                        <span className="ml-auto">{m.status} · {timeAgo(m.created_at)}</span>
                      </div>
                      <div className="mt-1.5 line-clamp-4 whitespace-pre-wrap text-[13px] leading-relaxed text-ink-soft">{m.body}</div>
                      {m.run_id && (
                        <Link to={`/runs/${m.run_id}`} className="gh-link mt-1.5 inline-block font-mono text-[11px]">
                          view run {shortId(m.run_id)} →
                        </Link>
                      )}
                    </div>
                  )
                })}
              </div>
            )}
          </section>
        </div>

        {/* right rail */}
        <div className="space-y-5">
          <section className="gh-card px-5 py-5">
            <div className="mb-3 flex items-center justify-between">
              <div className="eyebrow flex items-center gap-2 !text-ink"><BookOpen size={13} /> The charter</div>
              <span className="font-mono text-[10.5px] text-faint">v{a.version} · {fmtTime(c.created_at)}</span>
            </div>
            <blockquote className="display-italic border-l-2 border-accent pl-3.5 text-[19px] leading-snug text-ink">“{c.identity}”</blockquote>
            <div className="mt-4">
              <DataRow label="Domain">{c.domain}</DataRow>
              <DataRow label="Scope">{c.scope}</DataRow>
              {c.instructions && <DataRow label="Standing">{c.instructions}</DataRow>}
              <DataRow label="Model"><span className="mono text-[12px] text-ink">{c.model}</span></DataRow>
              <DataRow label="Tools">
                <div className="flex flex-wrap gap-1.5">
                  {c.tools.map((t) => (
                    <span key={t} className="tag !font-mono"><Wrench size={10} /> {t}</span>
                  ))}
                </div>
              </DataRow>
              <DataRow label="Delegates">
                {c.delegates.roles.length ? (
                  <div>
                    <div className="flex flex-wrap gap-1.5">
                      {c.delegates.roles.map((r) => (
                        <Link key={r} to={`/agents/${r}`} className="tag hover:!border-ink">→ {r}</Link>
                      ))}
                    </div>
                    <div className="mt-1.5 font-mono text-[10.5px] text-muted">
                      depth ≤ {c.delegates.max_depth} · parallel ≤ {c.delegates.max_parallel} · dispatches ≤ {c.delegates.max_dispatches}
                    </div>
                  </div>
                ) : (
                  <span className="text-muted">No delegated work. This agent works alone.</span>
                )}
              </DataRow>
              <DataRow label="Messages">
                {c.messaging.allow.length ? (
                  <div className="flex flex-wrap gap-1.5">
                    {c.messaging.allow.map((r) => (
                      <span key={r} className="tag">→ {r}</span>
                    ))}
                  </div>
                ) : (
                  <span className="text-muted">May not message other agents.</span>
                )}
              </DataRow>
            </div>
            <div className="mt-4 rounded-xl border border-ink/15 bg-paper-deep/45 px-3.5 py-3">
              <div className="eyebrow mb-2 flex items-center gap-1.5"><Coins size={11} /> Budget</div>
              <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
                {[
                  { l: 'cap', v: fmtCost(c.budget.max_cost_usd, 2) },
                  { l: 'turns', v: String(c.budget.max_turns) },
                  { l: 'wall', v: `${c.budget.max_wall_s}s` },
                  { l: 'out tok', v: String(c.budget.max_output_tokens) },
                ].map((x) => (
                  <div key={x.l}>
                    <div className="font-mono text-[13px] font-semibold text-ink">{x.v}</div>
                    <div className="font-mono text-[9.5px] uppercase tracking-wider text-muted">{x.l}</div>
                  </div>
                ))}
              </div>
            </div>
            {a.charters.length > 1 && (
              <div className="mt-4 border-t border-line pt-3">
                <div className="eyebrow mb-2">Charter history</div>
                <div className="flex flex-wrap gap-1.5">
                  {a.charters.map((ch, i) => (
                    <span key={ch.id} className={`tag ${i === 0 ? '!border-ink !text-ink' : '!text-muted'}`} title={`${ch.model} · ${fmtTime(ch.created_at)}`}>
                      v{ch.version}
                    </span>
                  ))}
                </div>
              </div>
            )}
          </section>

          <section className="gh-card px-5 py-5">
            <div className="eyebrow mb-3 flex items-center gap-2 !text-ink"><ShieldCheck size={13} /> At a glance</div>
            <div className="grid grid-cols-2 gap-3">
              {[
                { l: 'Total runs', v: String(a.stats.runs_total) },
                { l: 'Active now', v: String(a.stats.runs_active) },
                { l: 'Total spend', v: fmtCost(a.stats.spend_usd) },
                { l: 'Pending seals', v: String(a.stats.pending_approvals) },
              ].map((x) => (
                <div key={x.l} className="gh-card-flat px-3.5 py-3">
                  <div className="font-display text-[24px] leading-none text-ink">{x.v}</div>
                  <div className="mt-1.5 font-mono text-[10px] uppercase tracking-wider text-muted">{x.l}</div>
                </div>
              ))}
            </div>
            <p className="mt-3 text-[12px] leading-relaxed text-muted">
              Spend comes from the engine's own usage ledger, not the provider dashboard. Every agent has a stable id: <span className="mono text-ink-soft">{a.id}</span>.
            </p>
          </section>
        </div>
      </div>
    </div>
  )
}
