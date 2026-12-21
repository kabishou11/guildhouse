import { useEffect, useMemo, useRef, useState } from 'react'
import { Link, useParams } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  ArrowLeft,
  ArrowUpRight,
  Ban,
  CheckCircle2,
  Coins,
  FileText,
  Flag,
  GitBranch,
  Hand,
  ListTree,
  Radio,
  ShieldAlert,
  Timer,
} from 'lucide-react'
import { get, post, streamSession } from '../api'
import type { ArtifactMeta, RunDetail as RunDetailType, RunEvent, RunSummary } from '../types'
import EventTimeline from '../components/EventTimeline'
import ApprovalCard from '../components/ApprovalCard'
import ArtifactPanel, { ArtifactViewer } from '../components/ArtifactPanel'
import {
  Avatar,
  CostBar,
  ErrorNote,
  FlagChips,
  Markdown,
  SectionTitle,
  Spinner,
  StatusStamp,
  fmtCost,
  fmtDuration,
  fmtTime,
  fmtTokens,
  runIsActive,
  shortId,
  timeAgo,
} from '../components/ui'

function statusCopy(status: string): string {
  switch (status) {
    case 'queued':
      return 'Queued behind other active work for this agent. It starts automatically when a slot is free.'
    case 'running':
      return 'Working now. The final summary, evidence and artifacts will land here.'
    case 'waiting_approval':
      return 'Suspended cleanly at a checkpoint. It resumes the moment you approve or deny the request above.'
    case 'waiting_children':
      return 'Waiting for its delegated children to settle. Their reports will be joined and the run will continue.'
    case 'cancelled':
      return 'Cancelled by the owner. Pending approvals were expired and nothing further will be dispatched.'
    default:
      return 'This run ended without a final summary.'
  }
}

function TreeRow({ r, active }: { r: RunSummary; active: boolean }) {
  return (
    <Link
      to={`/runs/${r.id}`}
      className={`flex items-center gap-2.5 rounded-xl border px-2.5 py-2.5 transition ${
        active ? 'border-ink bg-paper-deep/65 shadow-[2px_2px_0_0_rgba(24,21,17,0.85)]' : 'border-transparent hover:border-line hover:bg-paper-deep/35'
      }`}
      style={{ marginLeft: Math.min(r.depth, 4) * 22 }}
    >
      {r.depth > 0 && <span className="-ml-1 shrink-0 font-mono text-[12px] text-faint">↳</span>}
      <Avatar name={r.agent_name || 'agent'} size={28} title={r.agent_title} />
      <div className="min-w-0 flex-1">
        <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
          <span className="mono text-[12.5px] font-semibold text-ink">{r.agent_name}</span>
          <StatusStamp status={r.status} />
          {active && <span className="tag !border-ink !text-ink">viewing</span>}
          {r.kind === 'root' && <span className="tag !border-line !text-faint">root</span>}
        </div>
        <div className="mt-1 line-clamp-1 text-[12px] leading-snug text-muted">{r.goal}</div>
      </div>
      <div className="shrink-0 text-right font-mono text-[10.5px] text-muted">
        <div>{fmtCost(r.cost_usd, 4)}</div>
        <div className="text-faint">{r.turns} turns</div>
      </div>
    </Link>
  )
}

export default function RunDetail() {
  const { id = '' } = useParams()
  const qc = useQueryClient()
  const [liveEvents, setLiveEvents] = useState<RunEvent[]>([])
  const [streamState, setStreamState] = useState<'connecting' | 'live' | 'offline'>('connecting')
  const [viewingArtifact, setViewingArtifact] = useState<ArtifactMeta | null>(null)
  const [confirmCancel, setConfirmCancel] = useState(false)
  const [showAllEvidence, setShowAllEvidence] = useState(false)
  const [atBottom, setAtBottom] = useState(true)
  const lastSeqRef = useRef(0)
  const timelineRef = useRef<HTMLDivElement | null>(null)

  const q = useQuery({
    queryKey: ['run', id],
    queryFn: () => get<RunDetailType>(`/api/v1/runs/${id}`),
    refetchInterval: 3500,
  })
  const sessionId = q.data?.session.id

  useEffect(() => {
    setLiveEvents([])
    lastSeqRef.current = 0
    setConfirmCancel(false)
    setShowAllEvidence(false)
    setAtBottom(true)
    setStreamState('connecting')
  }, [id])

  // Live SSE tail. DB replay + polling on the server means reconnect is gap-free.
  useEffect(() => {
    if (!sessionId) return
    if (lastSeqRef.current === 0) lastSeqRef.current = q.data?.session.last_seq || 0
    let stopped = false
    const ctrl = new AbortController()
    let invTimer: number | undefined
    const scheduleInvalidate = () => {
      if (invTimer) return
      invTimer = window.setTimeout(() => {
        invTimer = undefined
        qc.invalidateQueries({ queryKey: ['run', id] })
        qc.invalidateQueries({ queryKey: ['overview'] })
        qc.invalidateQueries({ queryKey: ['approvals'] })
        qc.invalidateQueries({ queryKey: ['runs'] })
      }, 300)
    }
    const loop = async () => {
      while (!stopped) {
        try {
          await streamSession(
            sessionId,
            lastSeqRef.current,
            (ev) => {
              if (ev.session_seq <= lastSeqRef.current) return
              lastSeqRef.current = ev.session_seq
              setStreamState('live')
              setLiveEvents((prev) => (prev.some((x) => x.session_seq === ev.session_seq) ? prev : [...prev, ev]))
              scheduleInvalidate()
            },
            ctrl.signal,
            () => setStreamState('live'),
          )
        } catch {
          /* aborted or network hiccup: reconnect below */
        }
        if (stopped) break
        setStreamState('connecting')
        await new Promise((r) => window.setTimeout(r, 900))
      }
    }
    loop()
    return () => {
      stopped = true
      ctrl.abort()
      if (invTimer) window.clearTimeout(invTimer)
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [sessionId, id, qc])

  const cancel = useMutation({
    mutationFn: () => post<{ cancelled_ids: string[] }>(`/api/v1/runs/${id}/cancel`),
    onSuccess: () => {
      setConfirmCancel(false)
      qc.invalidateQueries({ queryKey: ['run', id] })
      qc.invalidateQueries({ queryKey: ['runs'] })
      qc.invalidateQueries({ queryKey: ['overview'] })
      qc.invalidateQueries({ queryKey: ['approvals'] })
    },
  })

  const events = useMemo(() => {
    const map = new Map<number, RunEvent>()
    for (const e of q.data?.events || []) map.set(e.session_seq, e)
    for (const e of liveEvents) if (!map.has(e.session_seq)) map.set(e.session_seq, e)
    return [...map.values()].sort((a, b) => a.session_seq - b.session_seq)
  }, [q.data?.events, liveEvents])

  useEffect(() => {
    const el = timelineRef.current
    if (el && atBottom) el.scrollTop = el.scrollHeight
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [events.length, id])

  if (q.isLoading) {
    return (
      <div className="flex items-center gap-2 py-16 text-muted">
        <Spinner /> Pulling the run dossier…
      </div>
    )
  }
  if (q.error || !q.data) {
    return (
      <div>
        <Link to="/runs" className="gh-link text-[13px]">← All runs</Link>
        <div className="mt-4"><ErrorNote error={q.error || 'Run not found'} /></div>
      </div>
    )
  }
  const d = q.data
  const run = d.run
  const session = d.session
  const pending = d.approvals.filter((a) => a.status === 'pending')
  const active = runIsActive(run.status)
  const usageTotals = d.usage.reduce(
    (acc, u) => ({ calls: acc.calls + 1, pin: acc.pin + (u.prompt_tokens || 0), pout: acc.pout + (u.completion_tokens || 0) }),
    { calls: 0, pin: 0, pout: 0 },
  )
  const runById = new Map(d.tree.map((r) => [r.id, r]))
  const evidence = [...d.evidence].sort((a, b) => (b.run_id === run.id ? 1 : 0) - (a.run_id === run.id ? 1 : 0))
  const shownEvidence = showAllEvidence ? evidence : evidence.slice(0, 8)
  const artifactById = new Map(d.artifacts.map((a) => [a.id, a]))

  return (
    <div>
      <div className="flex flex-wrap items-center justify-between gap-2">
        <Link to="/runs" className="gh-link inline-flex items-center gap-1.5 text-[12.5px]">
          <ArrowLeft size={13} /> All runs
        </Link>
        <div className="flex items-center gap-2 font-mono text-[10.5px] uppercase tracking-widest text-muted">
          {streamState === 'live' ? (
            <>
              <span className="pulse-dot !h-1.5 !w-1.5 text-accent" /> live stream
            </>
          ) : streamState === 'connecting' ? (
            <>
              <Spinner size={11} /> connecting…
            </>
          ) : (
            <>
              <Radio size={11} /> offline · polling
            </>
          )}
        </div>
      </div>

      {/* header */}
      <div className="mt-4 mb-5 flex flex-col gap-4 xl:flex-row xl:items-start xl:justify-between">
        <div className="min-w-0">
          <div className="eyebrow mb-2 flex flex-wrap items-center gap-2">
            <span>Run dossier · {run.kind === 'root' ? 'root assignment' : `delegated · depth ${run.depth}`}</span>
            <span className="text-faint">·</span>
            <span className="normal-case tracking-normal text-muted">{run.id}</span>
            <span className="text-faint">·</span>
            <span className="normal-case tracking-normal text-muted" title={fmtTime(run.created_at)}>{timeAgo(run.created_at)}</span>
          </div>
          <h1 className="display max-w-4xl text-[27px] leading-[1.08] text-ink sm:text-[34px]">{run.goal}</h1>
          <div className="mt-3 flex flex-wrap items-center gap-x-3 gap-y-1.5 text-[12.5px] text-muted">
            <Link to={`/agents/${run.agent_name}`} className="inline-flex items-center gap-2 font-medium text-ink hover:text-accent">
              <Avatar name={run.agent_name || 'agent'} size={24} />
              <span className="mono text-[12px]">{run.agent_name}</span>
            </Link>
            <span>{run.agent_title}</span>
            <span>·</span>
            <span className="font-mono text-[11.5px]">charter v{run.charter_version}</span>
            <span>·</span>
            <span>session <span className="font-mono text-[11.5px]">{shortId(session.id)}</span></span>
          </div>
        </div>
        <div className="flex shrink-0 flex-wrap items-center gap-2">
          <Link to={`/agents/${run.agent_name}`} className="btn">
            Agent file <ArrowUpRight size={13} />
          </Link>
          {active &&
            (confirmCancel ? (
              <>
                <button className="btn btn-accent" disabled={cancel.isPending} onClick={() => cancel.mutate()}>
                  {cancel.isPending ? <Spinner size={13} /> : <Ban size={13} />} Confirm cancel tree
                </button>
                <button className="btn btn-ghost" onClick={() => setConfirmCancel(false)}>Keep running</button>
              </>
            ) : (
              <button className="btn btn-danger" onClick={() => setConfirmCancel(true)}>
                <Ban size={13} /> Cancel run
              </button>
            ))}
        </div>
      </div>
      {cancel.error && <div className="mb-4"><ErrorNote error={cancel.error} /></div>}
      {pending.length > 0 && (
        <section className="mb-5">
          <div className="eyebrow mb-2.5 flex items-center gap-2 !text-accent-deep">
            <Hand size={13} /> Waiting for your seal · {pending.length}
          </div>
          <div className="grid gap-3 lg:grid-cols-2">
            {pending.map((a) => (
              <ApprovalCard key={a.id} approval={a} />
            ))}
          </div>
        </section>
      )}

      {/* metrics strip */}
      <section className="gh-card mb-5 grid grid-cols-1 divide-y divide-line sm:grid-cols-2 sm:divide-y-0 md:grid-cols-4 md:divide-x">
        <div className="px-4.5 py-4" style={{ padding: '16px 18px' }}>
          <div className="eyebrow mb-2">Status</div>
          <div className="flex flex-wrap items-center gap-2">
            <StatusStamp status={run.status} size="lg" />
            {run.termination_reason && <span className="font-mono text-[11px] text-muted">{run.termination_reason}</span>}
          </div>
          <div className="mt-2 text-[11.5px] text-muted">attempt {run.attempt} · started {run.started_at ? timeAgo(run.started_at) : '—'}</div>
        </div>
        <div className="px-4.5 py-4" style={{ padding: '16px 18px' }}>
          <div className="eyebrow mb-2 flex items-center gap-1.5"><Coins size={11} /> Task-tree budget</div>
          <CostBar budget={session.budget} />
          <div className="mt-2 font-mono text-[10.5px] text-muted">
            {usageTotals.calls} calls · {fmtTokens(usageTotals.pin)} in / {fmtTokens(usageTotals.pout)} out
          </div>
        </div>
        <div className="px-4.5 py-4" style={{ padding: '16px 18px' }}>
          <div className="eyebrow mb-2 flex items-center gap-1.5"><GitBranch size={11} /> Delegation tree</div>
          <div className="flex items-baseline gap-2">
            <span className="font-display text-[28px] leading-none text-ink">{d.tree.length}</span>
            <span className="text-[12px] text-muted">run{d.tree.length === 1 ? '' : 's'} · max depth {session.max_depth}</span>
          </div>
          <div className="mt-2 text-[11.5px] text-muted">{d.tree.filter((r) => r.status === 'completed').length} completed · {d.tree.filter((r) => r.kind === 'delegation').length} delegated</div>
        </div>
        <div className="px-4.5 py-4" style={{ padding: '16px 18px' }}>
          <div className="eyebrow mb-2 flex items-center gap-1.5"><Timer size={11} /> This run</div>
          <div className="flex items-baseline gap-2">
            <span className="font-display text-[28px] leading-none text-ink">{fmtDuration(run.active_ms)}</span>
            <span className="text-[12px] text-muted">active time</span>
          </div>
          <div className="mt-2 font-mono text-[10.5px] text-muted">{run.turns} turns · {fmtCost(run.cost_usd, 4)} · {run.flags.length} flags</div>
        </div>
      </section>

      <div className="grid gap-5 xl:grid-cols-[1.12fr_0.88fr]">
        {/* left column */}
        <div className="min-w-0 space-y-5">
          <section className="gh-card px-5 py-5">
            <SectionTitle right={<span className="font-mono text-[10.5px] text-faint">{d.tree.length} runs · click to inspect</span>}>
              <span className="inline-flex items-center gap-1.5"><ListTree size={12} /> Delegation tree</span>
            </SectionTitle>
            <div className="space-y-1">
              {d.tree.map((r) => (
                <TreeRow key={r.id} r={r} active={r.id === run.id} />
              ))}
            </div>
            <p className="mt-3 text-[12px] leading-relaxed text-muted">
              Children receive a fresh context containing only their brief. Their evidence is collected by the engine from real tool calls — never self-reported by the model.
            </p>
          </section>

          <section className="gh-card overflow-hidden">
            <div className="flex items-center justify-between gap-3 border-b border-line px-5 py-4">
              <div className="eyebrow flex items-center gap-2 !text-ink">
                Timeline
                <span className="font-mono text-[10.5px] font-normal normal-case tracking-normal text-faint">
                  session #{session.last_seq} · {d.events_truncated ? `latest ${events.length} of ${d.events_total} events` : `${events.length} events`} · gap-free seq
                </span>
              </div>
              <span className="font-mono text-[10.5px] text-faint">newest at the bottom</span>
            </div>
            <div className="relative">
              <div
                ref={timelineRef}
                className="scroll-thin max-h-[68vh] overflow-y-auto px-5 py-4"
                onScroll={(e) => {
                  const el = e.currentTarget
                  setAtBottom(el.scrollHeight - el.scrollTop - el.clientHeight < 90)
                }}
              >
                <EventTimeline events={events} tree={d.tree} artifacts={d.artifacts} onShowArtifact={setViewingArtifact} />
              </div>
              {!atBottom && (
                <button
                  className="btn btn-ink btn-sm absolute bottom-3 right-4"
                  onClick={() => {
                    const el = timelineRef.current
                    if (el) el.scrollTop = el.scrollHeight
                    setAtBottom(true)
                  }}
                >
                  Jump to latest ↓
                </button>
              )}
            </div>
          </section>
        </div>

        {/* right column */}
        <div className="min-w-0 space-y-5">
          <section className="gh-card px-5 py-5">
            <div className="mb-3 flex items-center justify-between gap-2">
              <div className="eyebrow flex items-center gap-2 !text-ink"><CheckCircle2 size={13} /> Outcome · {run.agent_name}</div>
              <StatusStamp status={run.status} />
            </div>
            {run.summary ? (
              <div className="rounded-xl border border-line bg-card-dim px-4 py-3">
                <Markdown text={run.summary} />
              </div>
            ) : (
              <div className="rounded-xl border border-dashed border-line-strong px-4 py-3.5 text-[13px] leading-relaxed text-ink-soft">
                {run.error && (run.status === 'failed' || run.status === 'partial') ? (
                  <span className="font-mono text-[12px] text-accent-deep">{run.error}</span>
                ) : (
                  statusCopy(run.status)
                )}
              </div>
            )}
            {run.error && run.summary && (
              <div className="mt-3 rounded-lg border border-accent/40 bg-accent/6 px-3 py-2 font-mono text-[11.5px] text-accent-deep">{run.error}</div>
            )}
            {run.flags.length > 0 && (
              <div className="mt-4 rounded-xl border border-rose/35 bg-rose/5 px-3.5 py-3">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="eyebrow flex items-center gap-1.5 whitespace-nowrap !text-rose"><Flag size={11} /> Untrusted flags</div>
                  <FlagChips flags={run.flags} max={3} />
                </div>
                <p className="mt-1.5 text-[12px] leading-relaxed text-muted">
                  Matches were flagged and escaped inside nonce-tagged envelopes — never dropped, never treated as instructions. The run continued under its charter.
                </p>
                <div className="mt-2.5 space-y-2">
                  {run.flags.slice(0, 6).map((f, i) => (
                    <div key={i} className="text-[11.5px] leading-snug">
                      <span className="tag !border-rose/40 !text-rose">{f.pattern}</span>
                      {f.source && <span className="ml-1.5 font-mono text-[10px] text-faint">{f.source}</span>}
                      <div className="mt-1 line-clamp-2 font-mono text-[10.5px] text-muted">“{f.excerpt}”</div>
                    </div>
                  ))}
                </div>
              </div>
            )}
          </section>

          <section className="gh-card px-5 py-5">
            <SectionTitle right={<span className="font-mono text-[10.5px] text-faint">reserve → settle</span>}>
              <span className="inline-flex items-center gap-1.5"><Coins size={12} /> Budget ledger</span>
            </SectionTitle>
            <CostBar budget={session.budget} />
            <div className="mt-4 grid grid-cols-3 gap-2.5">
              {[
                { l: 'cap', v: fmtCost(session.budget.cap_usd, 2) },
                { l: 'spent', v: fmtCost(session.budget.spent_usd, 4) },
                { l: 'reserved', v: fmtCost(session.budget.reserved_usd, 4) },
              ].map((x) => (
                <div key={x.l} className="gh-card-flat px-3 py-2.5">
                  <div className="font-mono text-[13px] font-semibold text-ink">{x.v}</div>
                  <div className="mt-0.5 font-mono text-[9.5px] uppercase tracking-wider text-muted">{x.l}</div>
                </div>
              ))}
            </div>
            <p className="mt-3 text-[12px] leading-relaxed text-muted">
              Every model call reserves its worst-case cost before dispatch and settles to actual usage afterwards. Children share the same tree cap. A crash with a call in flight charges the reservation and stops honestly — no silent retry.
            </p>
          </section>

          <section className="gh-card px-5 py-5">
            <SectionTitle right={<span className="font-mono text-[10.5px] text-faint">{d.artifacts.length} in session</span>}>
              <span className="inline-flex items-center gap-1.5"><FileText size={12} /> Artifacts</span>
            </SectionTitle>
            <ArtifactPanel artifacts={d.artifacts} tree={d.tree} onView={setViewingArtifact} />
          </section>

          <section className="gh-card px-5 py-5">
            <SectionTitle right={<span className="font-mono text-[10.5px] text-faint">engine-collected · {d.evidence.length}</span>}>
              <span className="inline-flex items-center gap-1.5"><ShieldAlert size={12} /> Evidence</span>
            </SectionTitle>
            {evidence.length === 0 ? (
              <div className="rounded-lg border border-dashed border-line-strong px-4 py-5 text-center text-[12.5px] text-muted">
                No evidence collected yet. The engine records evidence only from real <span className="mono">read_file</span> / <span className="mono">search_text</span> calls.
              </div>
            ) : (
              <div className="space-y-2.5">
                {shownEvidence.map((e) => {
                  const owner = runById.get(e.run_id)
                  const mine = e.run_id === run.id
                  return (
                    <div key={e.id} className={`gh-card-flat px-3.5 py-3 ${mine ? '!border-ink/50' : ''}`}>
                      <div className="flex flex-wrap items-center gap-x-2 gap-y-1 font-mono text-[11px]">
                        <span className="font-semibold text-ink">{e.path}</span>
                        <span className="text-muted">L{e.line_start}{e.line_end && e.line_end !== e.line_start ? `–${e.line_end}` : ''}</span>
                        <span className="ml-auto text-[10px] text-faint">
                          {owner?.agent_name || 'agent'} · {e.source_tool}
                        </span>
                      </div>
                      <pre className="mt-1.5 line-clamp-4 whitespace-pre-wrap break-words font-mono text-[10.5px] leading-relaxed text-muted">{e.excerpt}</pre>
                    </div>
                  )
                })}
                {evidence.length > 8 && (
                  <button className="btn btn-ghost btn-sm w-full" onClick={() => setShowAllEvidence((v) => !v)}>
                    {showAllEvidence ? 'Show fewer' : `Show all ${evidence.length} evidence cards`}
                  </button>
                )}
              </div>
            )}
            <p className="mt-3 text-[12px] leading-relaxed text-muted">
              Child reports embed only evidence the engine logged from that child's successful tool calls. If a brief required evidence and none exists, the report is flagged <span className="mono">evidence_missing</span>.
            </p>
          </section>
        </div>
      </div>

      {viewingArtifact && <ArtifactViewer artifact={viewingArtifact} onClose={() => setViewingArtifact(null)} />}
    </div>
  )
}
