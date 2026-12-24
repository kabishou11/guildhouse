import { Link } from 'react-router-dom'
import {
  AlertTriangle,
  Ban,
  Bot,
  Check,
  CheckCircle2,
  CircleDot,
  Coins,
  FileText,
  Flag,
  GitBranch,
  Hand,
  Layers,
  Play,
  Send,
  ShieldAlert,
  Wrench,
  X,
} from 'lucide-react'
import type { ReactNode } from 'react'
import type { ArtifactMeta, RunEvent, RunSummary } from '../types'
import { Avatar, StatusStamp, fmtBytes, fmtClock, fmtCost, fmtTokens, shortId, statusColor } from './ui'

function Shell({
  icon,
  color,
  children,
  seq,
  ts,
  last,
}: {
  icon: ReactNode
  color: string
  children: ReactNode
  seq: number
  ts: string
  last: boolean
}) {
  return (
    <div className="relative flex gap-3 pb-4 last:pb-1">
      {!last && <span className="absolute left-[11px] top-[24px] bottom-0 w-px bg-line" />}
      <span
        className="relative z-10 mt-0.5 flex h-[23px] w-[23px] shrink-0 items-center justify-center rounded-full border bg-card"
        style={{ borderColor: color, color }}
      >
        {icon}
      </span>
      <div className="min-w-0 flex-1">
        <div className="flex items-start justify-between gap-2">
          <div className="min-w-0 flex-1">{children}</div>
          <span className="shrink-0 pt-0.5 font-mono text-[10px] text-faint" title={`session #${seq}`}>
            {fmtClock(ts)} · #{seq}
          </span>
        </div>
      </div>
    </div>
  )
}

const line = 'text-[12.5px] leading-relaxed text-ink-soft'

export default function EventTimeline({
  events,
  tree,
  artifacts = [],
  onShowArtifact,
}: {
  events: RunEvent[]
  tree: RunSummary[]
  artifacts?: ArtifactMeta[]
  onShowArtifact?: (a: ArtifactMeta) => void
}) {
  const runById = new Map(tree.map((r) => [r.id, r]))
  const artifactById = new Map(artifacts.map((a) => [a.id, a]))
  const agentOf = (runId?: string | null) => (runId && runById.get(runId)?.agent_name) || 'agent'

  // Coalesce raw model-stream chunks (llm.delta) into one row per streamed turn.
  type Row = { kind: 'event'; ev: RunEvent } | { kind: 'stream'; text: string; chunks: number; seq: number; ts: string; runId: string | null }
  const rows: Row[] = []
  for (const ev of events) {
    const p = ev.payload || {}
    if (ev.type === 'llm.delta') {
      const runId = (ev.run_id || p.run_id || null) as string | null
      const prev = rows[rows.length - 1]
      if (prev && prev.kind === 'stream' && prev.runId === runId) {
        prev.text += String(p.text || '')
        prev.chunks += 1
        prev.seq = ev.session_seq
        prev.ts = ev.ts
      } else {
        rows.push({ kind: 'stream', text: String(p.text || ''), chunks: 1, seq: ev.session_seq, ts: ev.ts, runId })
      }
    } else {
      rows.push({ kind: 'event', ev })
    }
  }

  if (!events.length) {
    return <div className="py-6 text-center text-[12.5px] text-muted">No events yet. The timeline fills in as the run progresses.</div>
  }

  return (
    <div>
      {rows.map((row, idx) => {
        if (row.kind === 'stream') {
          return (
            <Shell key={`stream-${row.seq}`} icon={<CircleDot size={12} />} color="#2b5a86" seq={row.seq} ts={row.ts} last={idx === rows.length - 1}>
              <div className={line}>
                <span className="font-medium text-ink">{agentOf(row.runId)}</span> streamed{' '}
                <span className="font-mono text-[10.5px] text-faint">{row.chunks} chunks</span>
                {row.text ? (
                  <div className="scroll-thin mt-1 max-h-20 overflow-auto whitespace-pre-wrap break-words rounded-md border border-line bg-paper-deep/40 px-2.5 py-1.5 font-mono text-[11px] leading-relaxed text-ink-soft">
                    {row.text}
                  </div>
                ) : null}
              </div>
            </Shell>
          )
        }
        const ev = row.ev
        const p = ev.payload || {}
        const last = idx === rows.length - 1
        const agent = agentOf(ev.run_id || p.run_id)
        const key = ev.session_seq
        const shell = (icon: ReactNode, color: string, body: ReactNode) => (
          <Shell key={key} icon={icon} color={color} seq={ev.session_seq} ts={ev.ts} last={last}>
            {body}
          </Shell>
        )
        switch (ev.type) {
          case 'run.created':
            return shell(
              <Layers size={12} />,
              '#7b7160',
              <div className={line}>
                <span className="font-medium text-ink">{p.agent || agent}</span> created as {p.kind === 'root' ? 'root run' : 'delegated child'}
                {p.depth ? <span className="text-muted"> · depth {p.depth}</span> : null}
                {p.goal_preview && <div className="mt-0.5 text-[12px] text-muted">“{p.goal_preview}”</div>}
              </div>,
            )
          case 'run.started':
            return shell(
              <Play size={11} />,
              '#2b5a86',
              <div className={line}>
                <span className="font-medium text-ink">{p.agent || agent}</span> started
                <span className="text-muted"> · attempt {p.attempt}</span>
              </div>,
            )
          case 'assistant.message':
            return shell(
              <Bot size={12} />,
              '#181511',
              <div className="rounded-lg border border-line bg-card px-3.5 py-3">
                <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
                  <Avatar name={p.agent || agent} size={20} />
                  <span className="mono text-[11.5px] font-semibold text-ink">{p.agent || agent}</span>
                  <span className="font-mono text-[10.5px] text-faint">
                    turn {p.turn} · {fmtTokens((p.tokens_in || 0) + (p.tokens_out || 0))} tok · {fmtCost(p.cost_usd, 4)}
                  </span>
                </div>
                {p.text ? <div className="mt-2 whitespace-pre-wrap break-words text-[13px] leading-relaxed text-ink-soft">{p.text}</div> : null}
                {p.tool_calls?.length > 0 && (
                  <div className="mt-2 flex flex-wrap items-center gap-1.5">
                    {p.tool_calls.map((tc: { id: string; name: string }) => (
                      <span key={tc.id} className="tag !bg-paper-deep/60">
                        <Wrench size={10} /> {tc.name}
                      </span>
                    ))}
                  </div>
                )}
              </div>,
            )
          case 'tool.result': {
            const ok = p.ok !== false
            const color = ok ? '#2b6a4b' : '#b1351b'
            return shell(
              ok ? <Check size={12} /> : <X size={12} />,
              color,
              <div>
                <div className="flex flex-wrap items-center gap-2 text-[12.5px]">
                  <span className="mono font-medium text-ink">{p.tool}</span>
                  <span className="font-mono text-[10.5px] text-faint">{shortId(String(p.tool_call_id || ''))}</span>
                  {p.flags > 0 && <span className="stamp stamp-straight !border-rose !text-rose">{p.flags} untrusted flag{p.flags > 1 ? 's' : ''}</span>}
                  {p.evidence_count > 0 && <span className="tag !border-green/40 !text-green">{p.evidence_count} evidence</span>}
                </div>
                {p.ok === false ? (
                  <div className="mt-1 rounded-md border border-accent/35 bg-accent/6 px-2.5 py-2 font-mono text-[11px] leading-relaxed text-accent-deep">{p.error || p.preview}</div>
                ) : (
                  <pre className="scroll-thin mt-1.5 max-h-28 overflow-auto whitespace-pre-wrap break-words rounded-md border border-line bg-paper-deep/50 px-2.5 py-2 font-mono text-[11px] leading-relaxed text-ink-soft">{p.preview}</pre>
                )}
              </div>,
            )
          }
          case 'policy.denied':
            return shell(
              <ShieldAlert size={12} />,
              '#b1351b',
              <div className="rounded-lg border border-accent/40 bg-accent/6 px-3 py-2 text-[12.5px] leading-relaxed">
                <span className="font-semibold text-accent-deep">Denied by policy</span>
                <span className="text-muted"> · </span>
                <span className="mono text-[11.5px] text-ink">{p.tool}</span>
                <div className="mt-0.5 text-[12px] text-ink-soft">{p.reason}</div>
              </div>,
            )
          case 'delegation.started':
            return shell(
              <GitBranch size={12} />,
              '#684a92',
              <div className={line}>
                <span className="font-medium text-ink">{agent}</span> delegated to <span className="mono font-medium text-ink">{p.role}</span>
                <span className="text-muted"> · </span>
                <Link to={`/runs/${p.child_run_id}`} className="gh-link mono text-[12px]">
                  child run {shortId(p.child_run_id)}
                </Link>
                <span className="text-muted"> · depth {p.depth}</span>
              </div>,
            )
          case 'delegation.completed': {
            const color = statusColor(p.status)
            return shell(
              <CheckCircle2 size={12} />,
              color,
              <div className={line}>
                <span className="font-medium text-ink">{p.role}</span> returned <span style={{ color }} className="font-medium">{p.status}</span>
                <span className="text-muted"> · {p.evidence || 0} evidence · {fmtCost(p.cost_usd, 4)}</span>
                {p.flags > 0 && <span className="text-rose"> · {p.flags} flags</span>}
              </div>,
            )
          }
          case 'approval.requested':
            return shell(
              <Hand size={12} />,
              '#d5472a',
              <div className="flex flex-wrap items-center gap-x-2 gap-y-1 text-[12.5px]">
                <span className="font-medium text-accent-deep">Approval requested</span>
                <span className="text-ink-soft">{p.summary}</span>
                {p.path && <span className="mono text-[11px] text-muted">{p.path}</span>}
                <Link to="/approvals" className="gh-link text-[12px]">
                  open inbox →
                </Link>
              </div>,
            )
          case 'approval.decided': {
            const approved = p.decision === 'approved'
            return shell(
              approved ? <Check size={12} /> : <X size={12} />,
              approved ? '#2b6a4b' : '#b1351b',
              <div className={line}>
                <span className="font-medium text-ink">Owner {approved ? 'approved' : 'denied'}</span>
                <span className="text-muted"> {p.summary || p.tool}</span>
                {p.reason ? <span className="text-muted"> — “{p.reason}”</span> : null}
              </div>,
            )
          }
          case 'artifact.created': {
            const art = artifactById.get(p.artifact_id)
            return shell(
              <FileText size={12} />,
              '#2b6a4b',
              <div className="flex flex-wrap items-center gap-x-2 gap-y-1 text-[12.5px]">
                <span className="font-medium text-ink">Artifact published</span>
                <span className="mono text-[12px] text-ink">{p.name}</span>
                <span className="text-muted">{fmtBytes(p.size_bytes || 0)}</span>
                {onShowArtifact && art && (
                  <button className="gh-link text-[12px]" onClick={() => onShowArtifact(art)}>
                    view
                  </button>
                )}
              </div>,
            )
          }
          case 'budget.warn':
            return shell(
              <Coins size={12} />,
              '#a56b14',
              <div className="rounded-md border border-amber/40 bg-amber/8 px-3 py-1.5 text-[12px] text-ink-soft">
                <span className="font-medium text-amber">Budget warning</span> · {fmtCost(p.spent_usd, 4)} spent of {fmtCost(p.cap_usd, 2)} cap ({p.reserved_usd > 0 ? `${fmtCost(p.reserved_usd, 4)} reserved` : '80%+ used'})
              </div>,
            )
          case 'budget.exceeded':
            return shell(
              <AlertTriangle size={12} />,
              '#b1351b',
              <div className="rounded-md border border-accent/40 bg-accent/8 px-3 py-1.5 text-[12px] text-ink-soft">
                <span className="font-medium text-accent-deep">Budget hard stop</span> · {p.reason} · spent {fmtCost(p.spent_usd, 4)} vs cap {fmtCost(p.cap_usd, 2)}
              </div>,
            )
          case 'run.flag':
            return shell(
              <Flag size={12} />,
              '#ad3a68',
              <div className="rounded-lg border border-rose/35 bg-rose/5 px-3 py-2">
                <div className="flex flex-wrap items-center gap-1.5">
                  <span className="text-[12px] font-semibold text-rose">Untrusted content flagged</span>
                  <span className="font-mono text-[10.5px] text-muted">from {p.source}</span>
                </div>
                <div className="mt-1.5 space-y-1">
                  {(p.flags || []).slice(0, 4).map((f: { pattern: string; excerpt: string }, i: number) => (
                    <div key={i} className="text-[11.5px] leading-snug text-ink-soft">
                      <span className="tag !border-rose/40 !text-rose">{f.pattern}</span> <span className="mono text-[11px] text-muted">“{(f.excerpt || '').slice(0, 120)}”</span>
                    </div>
                  ))}
                </div>
              </div>,
            )
          case 'message.sent':
            return shell(
              <Send size={11} />,
              '#2b5a86',
              <div className={line}>
                <span className="font-medium text-ink">{agent}</span> queued a message for <span className="mono text-ink">{p.to}</span>
                {p.preview && <span className="text-muted"> — “{p.preview}”</span>}
              </div>,
            )
          case 'run.status':
            return shell(
              <CircleDot size={12} />,
              statusColor(p.status),
              <div className={line}>
                <span className="text-muted">Status → </span>
                <span className="font-medium" style={{ color: statusColor(p.status) }}>
                  {p.status}
                </span>
                {p.reason === 'children_joined' && <span className="text-muted"> · all children settled</span>}
                {p.status === 'waiting_approval' && <span className="text-muted"> · waiting for a human decision</span>}
                {p.status === 'waiting_children' && <span className="text-muted"> · {p.child_run_ids?.length || 0} child run(s) in flight</span>}
              </div>,
            )
          case 'run.cancelled':
            return shell(
              <Ban size={12} />,
              '#7b7160',
              <div className={line}>
                Cancelled — <span className="text-muted">{p.reason || 'owner cancelled'}</span>
              </div>,
            )
          case 'run.finished': {
            const st = p.status || 'completed'
            const color = statusColor(st)
            return shell(
              st === 'completed' ? <Check size={12} /> : st === 'failed' ? <X size={12} /> : <CircleDot size={12} />,
              color,
              <div className="rounded-lg border px-3.5 py-3" style={{ borderColor: `${color}66`, background: `${color}0d` }}>
                <div className="flex flex-wrap items-center gap-2">
                  <StatusStamp status={st} />
                  <span className="mono text-[11.5px] font-medium text-ink">{p.agent || agent}</span>
                  <span className="font-mono text-[10.5px] text-muted">{p.termination_reason} · {p.turns} turns · {fmtCost(p.cost_usd, 4)}</span>
                </div>
                {p.summary_preview && <div className="mt-2 text-[12.5px] leading-relaxed text-ink-soft">{p.summary_preview}</div>}
                {p.error && !p.summary_preview && <div className="mt-2 font-mono text-[11px] text-accent-deep">{p.error}</div>}
              </div>,
            )
          }
          default:
            return shell(
              <CircleDot size={11} />,
              '#7b7160',
              <div className="mono text-[11.5px] text-muted">
                {ev.type} {Object.keys(p).length ? JSON.stringify(p).slice(0, 160) : ''}
              </div>,
            )
        }
      })}
    </div>
  )
}
