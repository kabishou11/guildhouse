import { useEffect, useState } from 'react'
import { Link, useNavigate, useParams } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  Archive,
  ArrowLeft,
  CheckCircle2,
  Clock,
  ExternalLink,
  History,
  Link2,
  ListTodo,
  Pencil,
  Plus,
  RotateCcw,
  Send,
  Trash2,
  UserPlus,
  X,
} from 'lucide-react'
import { api, get, post } from '../api'
import type { Agent, TopicActivity, TopicDetail as TopicDetailType } from '../types'
import {
  Avatar,
  ErrorNote,
  Spinner,
  StatusStamp,
  fmtTime,
  shortId,
  timeAgo,
} from '../components/ui'

function activityView(a: TopicActivity): { icon: React.ReactNode; text: React.ReactNode; color: string } {
  const p = a.payload || {}
  switch (a.type) {
    case 'topic.created':
      return { icon: <ListTodo size={12} />, color: '#181511', text: <>Topic created · responsible <b>{p.responsible}</b>{p.participants?.length ? ` · participants ${p.participants.join(', ')}` : ''}</> }
    case 'brief.updated':
      return { icon: <Pencil size={12} />, color: '#2b5a86', text: <>Brief updated to <b>v{p.version}</b>{p.summary_preview ? <span className="text-muted"> — “{p.summary_preview}”</span> : null}</> }
    case 'waiting.updated':
      return { icon: <Clock size={12} />, color: '#a56b14', text: p.waiting_on ? <>Waiting on: <b>{p.waiting_on}</b></> : <>Waiting cleared — topic active again</> }
    case 'result.ready':
      return { icon: <CheckCircle2 size={12} />, color: '#2b6a4b', text: <>Result ready at <b>brief v{p.brief_version}</b>{p.note ? <span className="text-muted"> — “{p.note}”</span> : null}</> }
    case 'note':
      return { icon: <Send size={11} />, color: '#684a92', text: <><b>{a.actor}</b> added a note: <span className="text-ink-soft">{p.text}</span></> }
    case 'participant.added':
    case 'participant.updated':
      return { icon: <UserPlus size={12} />, color: '#2b5a86', text: <>{a.actor} {a.type === 'participant.added' ? 'added' : 'updated'} participant <b>{p.agent}</b>{p.responsibility ? ` — ${p.responsibility}` : ''}</> }
    case 'participant.removed':
      return { icon: <X size={12} />, color: '#7b7160', text: <>Removed participant <b>{p.agent}</b></> }
    case 'link.added':
      return { icon: <Link2 size={12} />, color: '#2b5a86', text: <>Linked {p.kind} <span className="mono text-[11.5px]">{p.ref}</span>{p.label ? ` (${p.label})` : ''}</> }
    case 'link.removed':
      return { icon: <X size={12} />, color: '#7b7160', text: <>Removed link {p.kind} <span className="mono text-[11.5px]">{p.ref}</span></> }
    case 'topic.updated':
      return { icon: <Pencil size={12} />, color: '#7b7160', text: <>Topic metadata updated ({Array.isArray(p.fields) ? p.fields.join(', ') : 'fields'})</> }
    case 'topic.archived':
      return { icon: <Archive size={12} />, color: '#7b7160', text: <>Topic archived</> }
    case 'topic.reopened':
      return { icon: <RotateCcw size={12} />, color: '#a56b14', text: <>Topic reopened</> }
    default:
      return { icon: <History size={12} />, color: '#7b7160', text: <span className="mono">{a.type} {JSON.stringify(p).slice(0, 100)}</span> }
  }
}

export default function TopicDetail() {
  const { id = '' } = useParams()
  const navigate = useNavigate()
  const qc = useQueryClient()
  const q = useQuery({ queryKey: ['topic', id], queryFn: () => get<TopicDetailType>(`/api/v1/topics/${id}`), refetchInterval: 4000 })
  const agentsQ = useQuery({ queryKey: ['agents'], queryFn: () => get<{ agents: Agent[] }>('/api/v1/agents') })

  const [editing, setEditing] = useState(false)
  const [form, setForm] = useState({ summary: '', facts: '', next: '', limitations: '' })
  const [waitingInput, setWaitingInput] = useState('')
  const [resultNote, setResultNote] = useState('')
  const [partAgent, setPartAgent] = useState('')
  const [partResp, setPartResp] = useState('')
  const [linkKind, setLinkKind] = useState('run')
  const [linkRef, setLinkRef] = useState('')
  const [linkLabel, setLinkLabel] = useState('')
  const [actionError, setActionError] = useState('')

  const topic = q.data
  useEffect(() => {
    setEditing(false)
    setWaitingInput(topic?.waiting_on || '')
    setResultNote('')
    setActionError('')
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [id])

  const invalidate = () => {
    qc.invalidateQueries({ queryKey: ['topic', id] })
    qc.invalidateQueries({ queryKey: ['topics'] })
    qc.invalidateQueries({ queryKey: ['search'] })
  }
  const onError = (err: unknown) => {
    setActionError(err instanceof Error ? err.message : String(err))
    qc.invalidateQueries({ queryKey: ['topic', id] })
  }

  const saveBrief = useMutation({
    mutationFn: () =>
      post(`/api/v1/topics/${id}/brief`, {
        summary: form.summary,
        facts: form.facts,
        next: form.next,
        limitations: form.limitations,
        if_version: topic?.brief.version,
      }),
    onSuccess: () => {
      setEditing(false)
      setActionError('')
      invalidate()
    },
    onError,
  })
  const setWaiting = useMutation({
    mutationFn: (value: string) => post(`/api/v1/topics/${id}/waiting`, { waiting_on: value }),
    onSuccess: () => {
      setActionError('')
      invalidate()
    },
    onError,
  })
  const publishResult = useMutation({
    mutationFn: () => post(`/api/v1/topics/${id}/result`, { note: resultNote.trim() }),
    onSuccess: () => {
      setResultNote('')
      setActionError('')
      invalidate()
    },
    onError,
  })
  const setStatus = useMutation({
    mutationFn: (action: 'archive' | 'reopen') => post(`/api/v1/topics/${id}/${action}`),
    onSuccess: () => {
      setActionError('')
      invalidate()
    },
    onError,
  })
  const addParticipant = useMutation({
    mutationFn: () => post(`/api/v1/topics/${id}/participants`, { agent: partAgent, responsibility: partResp }),
    onSuccess: () => {
      setPartAgent('')
      setPartResp('')
      setActionError('')
      invalidate()
    },
    onError,
  })
  const removeParticipant = useMutation({
    mutationFn: (name: string) => api(`/api/v1/topics/${id}/participants/${name}`, { method: 'DELETE' }),
    onSuccess: () => {
      setActionError('')
      invalidate()
    },
    onError,
  })
  const addLink = useMutation({
    mutationFn: () => post(`/api/v1/topics/${id}/links`, { kind: linkKind, ref: linkRef.trim(), label: linkLabel.trim() }),
    onSuccess: () => {
      setLinkRef('')
      setLinkLabel('')
      setActionError('')
      invalidate()
    },
    onError,
  })
  const removeLink = useMutation({
    mutationFn: (linkId: number) => api(`/api/v1/topics/${id}/links/${linkId}`, { method: 'DELETE' }),
    onSuccess: () => {
      setActionError('')
      invalidate()
    },
    onError,
  })

  if (q.isLoading) {
    return (
      <div className="flex items-center gap-2 py-16 text-muted">
        <Spinner /> Opening the topic record…
      </div>
    )
  }
  if (q.error || !topic) {
    return (
      <div>
        <Link to="/topics" className="gh-link text-[13px]">← All topics</Link>
        <div className="mt-4"><ErrorNote error={q.error || 'Topic not found'} /></div>
      </div>
    )
  }

  const b = topic.brief
  const agents = agentsQ.data?.agents || []
  const addable = agents.filter((a) => a.name !== topic.responsible_name && !topic.participants.some((p) => p.agent_id === a.id))
  const closed = topic.status === 'resolved' || topic.status === 'archived'

  const startEdit = () => {
    setForm({ summary: b.summary, facts: b.facts, next: b.next, limitations: b.limitations })
    setEditing(true)
    setActionError('')
  }
  const linkTarget = (kind: string, ref: string): string | null => {
    if (kind === 'run' && ref.startsWith('run_')) return `/runs/${ref}`
    if (kind === 'artifact') return null
    if (kind === 'url' && /^https?:\/\//i.test(ref)) return ref
    return null
  }

  return (
    <div>
      <div className="flex flex-wrap items-center justify-between gap-2">
        <Link to="/topics" className="gh-link inline-flex items-center gap-1.5 text-[12.5px]">
          <ArrowLeft size={13} /> All topics
        </Link>
        <span className="font-mono text-[10.5px] text-faint">
          {topic.id} · created {timeAgo(topic.created_at)} · updated {timeAgo(topic.updated_at)}
        </span>
      </div>

      <div className="mt-4 mb-5">
        <div className="eyebrow mb-2 flex flex-wrap items-center gap-2">
          <span>Topic · brief v{b.version}{topic.result_ready_version ? ` · result ready v${topic.result_ready_version}` : ''}</span>
        </div>
        <h1 className="display max-w-4xl text-[30px] leading-[1.06] text-ink sm:text-[38px]">{topic.title}</h1>
        <div className="mt-3 flex flex-wrap items-center gap-x-3 gap-y-2 text-[12.5px] text-muted">
          <StatusStamp status={topic.status} />
          <span className="inline-flex items-center gap-2">
            <Avatar name={topic.responsible_name} size={24} title={topic.responsible_title} />
            responsible <Link to={`/agents/${topic.responsible_name}`} className="mono font-medium text-ink hover:text-accent">{topic.responsible_name}</Link>
          </span>
          {topic.closed_at && <span>· closed {fmtTime(topic.closed_at)}</span>}
        </div>
      </div>

      {actionError && <div className="mb-4"><ErrorNote error={actionError} /></div>}

      <div className="grid gap-5 xl:grid-cols-[1.12fr_0.88fr]">
        <div className="min-w-0 space-y-5">
          <section className="gh-card px-5 py-5">
            <div className="grid gap-4 sm:grid-cols-2">
              <div>
                <div className="eyebrow mb-1.5">Purpose</div>
                <div className="text-[13.5px] leading-relaxed text-ink-soft">{topic.purpose}</div>
              </div>
              <div>
                <div className="eyebrow mb-1.5">Completion boundary</div>
                <div className="text-[13.5px] leading-relaxed text-ink-soft">{topic.completion_boundary}</div>
              </div>
            </div>
            {topic.waiting_on && (
              <div className="mt-4 flex items-start gap-2 rounded-xl border border-amber/40 bg-amber/8 px-3.5 py-2.5 text-[13px] text-ink-soft">
                <Clock size={14} className="mt-0.5 shrink-0 text-amber" />
                <span><b>Waiting on:</b> {topic.waiting_on}</span>
              </div>
            )}
          </section>

          <section className="gh-card px-5 py-5">
            <div className="mb-3 flex items-center justify-between gap-2">
              <div className="eyebrow flex items-center gap-2 !text-ink">
                <Pencil size={12} /> Current brief · v{b.version}
              </div>
              <div className="flex items-center gap-2">
                <span className="font-mono text-[10.5px] text-faint">by {b.updated_by || '—'}</span>
                {!editing && !closed && (
                  <button className="btn btn-sm" onClick={startEdit}><Pencil size={12} /> Edit brief</button>
                )}
              </div>
            </div>
            {editing ? (
              <div>
                {[
                  { key: 'summary', label: 'Summary — current cross-domain conclusion', rows: 3 },
                  { key: 'facts', label: 'Verified facts', rows: 4 },
                  { key: 'next', label: 'Next concrete action', rows: 2 },
                  { key: 'limitations', label: 'Limitations / open boundaries', rows: 2 },
                ].map((f) => (
                  <div key={f.key} className="mb-3">
                    <label className="field-label" htmlFor={`tb-${f.key}`}>{f.label}</label>
                    <textarea
                      id={`tb-${f.key}`}
                      className="textarea"
                      rows={f.rows}
                      value={form[f.key as keyof typeof form]}
                      onChange={(e) => setForm((prev) => ({ ...prev, [f.key]: e.target.value }))}
                    />
                  </div>
                ))}
                <div className="flex flex-wrap items-center gap-2">
                  <button className="btn btn-accent" disabled={saveBrief.isPending} onClick={() => saveBrief.mutate()}>
                    {saveBrief.isPending ? <Spinner size={13} /> : <CheckCircle2 size={14} />} Save as v{b.version + 1}
                  </button>
                  <button className="btn btn-ghost" onClick={() => { setEditing(false); setActionError('') }}>Cancel</button>
                  <span className="font-mono text-[10.5px] text-faint">optimistic lock · if_version={b.version}</span>
                </div>
                {Boolean(saveBrief.error) && <div className="mt-3"><ErrorNote error={saveBrief.error} /></div>}
              </div>
            ) : (
              <div className="space-y-3">
                {[
                  { label: 'Summary', value: b.summary },
                  { label: 'Verified facts', value: b.facts },
                  { label: 'Next action', value: b.next },
                  { label: 'Limitations', value: b.limitations },
                ].map((f) => (
                  <div key={f.label} className="rounded-xl border border-line bg-card-dim px-4 py-3">
                    <div className="eyebrow mb-1">{f.label}</div>
                    {f.value ? (
                      <div className="whitespace-pre-wrap text-[13.5px] leading-relaxed text-ink-soft">{f.value}</div>
                    ) : (
                      <div className="text-[12.5px] text-faint">Not recorded yet.</div>
                    )}
                  </div>
                ))}
              </div>
            )}
            <p className="mt-3 text-[12px] leading-relaxed text-muted">
              The brief is the shared truth for this topic. The responsible agent updates it with <span className="mono">topic_update</span> and an
              optimistic <span className="mono">if_version</span>; participants may only add notes.
            </p>
          </section>

          <section className="gh-card px-5 py-5">
            <div className="mb-3 flex items-center justify-between">
              <div className="eyebrow flex items-center gap-2 !text-ink"><History size={12} /> Activity</div>
              <span className="font-mono text-[10.5px] text-faint">{topic.activity.length} entries · causal log</span>
            </div>
            <div className="scroll-thin max-h-[52vh] space-y-0 overflow-y-auto pr-1">
              {topic.activity.map((a, idx) => {
                const v = activityView(a)
                return (
                  <div key={a.seq} className="relative flex gap-3 pb-3.5 last:pb-0">
                    {idx < topic.activity.length - 1 && <span className="absolute left-[11px] top-[24px] bottom-0 w-px bg-line" />}
                    <span className="relative z-10 mt-0.5 flex h-[23px] w-[23px] shrink-0 items-center justify-center rounded-full border bg-card" style={{ color: v.color, borderColor: v.color }}>
                      {v.icon}
                    </span>
                    <div className="min-w-0 flex-1">
                      <div className="flex items-start justify-between gap-2">
                        <div className="text-[12.5px] leading-relaxed text-ink-soft">{v.text}</div>
                        <span className="shrink-0 font-mono text-[10px] text-faint" title={fmtTime(a.ts)}>#{a.seq} · {timeAgo(a.ts)}</span>
                      </div>
                      <div className="mt-0.5 font-mono text-[10px] text-faint">{a.actor}</div>
                    </div>
                  </div>
                )
              })}
            </div>
          </section>
        </div>

        <div className="min-w-0 space-y-5">
          <section className="gh-card px-5 py-5">
            <div className="eyebrow mb-3 flex items-center gap-2 !text-ink"><Clock size={12} /> State &amp; decisions</div>
            {closed ? (
              <div className="space-y-3">
                {topic.status === 'resolved' ? (
                  <div className="rounded-xl border border-green/35 bg-green/5 px-3.5 py-3 text-[13px] leading-relaxed text-ink-soft">
                    <b>Result ready</b> at brief v{topic.result_ready_version}. The responsible agent declared this brief version complete.
                  </div>
                ) : (
                  <div className="rounded-xl border border-line bg-card-dim px-3.5 py-3 text-[13px] leading-relaxed text-muted">
                    Archived. Reopen to continue working on this topic.
                  </div>
                )}
                <div className="flex flex-wrap gap-2">
                  <button className="btn" disabled={setStatus.isPending} onClick={() => setStatus.mutate('reopen')}>
                    <RotateCcw size={13} /> Reopen topic
                  </button>
                  {topic.status === 'resolved' && (
                    <button className="btn btn-ghost" disabled={setStatus.isPending} onClick={() => setStatus.mutate('archive')}>
                      <Archive size={13} /> Archive
                    </button>
                  )}
                </div>
              </div>
            ) : (
              <div className="space-y-4">
                <div>
                  <label className="field-label" htmlFor="tp-wait">Waiting on (what external condition blocks progress?)</label>
                  <div className="flex items-center gap-2">
                    <input id="tp-wait" className="input !py-1.5 !text-[12.5px]" placeholder="e.g. CI run #481, auditor sign-off, customer reply" value={waitingInput} onChange={(e) => setWaitingInput(e.target.value)} />
                    <button className="btn btn-sm" disabled={setWaiting.isPending} onClick={() => setWaiting.mutate(waitingInput.trim())}>Set</button>
                  </div>
                  {topic.waiting_on && (
                    <button className="gh-link mt-1.5 text-[11.5px]" onClick={() => { setWaitingInput(''); setWaiting.mutate('') }}>Clear waiting state</button>
                  )}
                </div>
                <div className="border-t border-line pt-4">
                  <label className="field-label" htmlFor="tp-note">Publish result ready (brief v{b.version})</label>
                  <input id="tp-note" className="input !py-1.5 !text-[12.5px]" placeholder="optional note for the record" value={resultNote} onChange={(e) => setResultNote(e.target.value)} />
                  <button className="btn btn-accent mt-2.5 w-full" disabled={publishResult.isPending} onClick={() => publishResult.mutate()}>
                    {publishResult.isPending ? <Spinner size={13} /> : <CheckCircle2 size={14} />} Mark result ready
                  </button>
                  <p className="mt-1.5 text-[11.5px] leading-relaxed text-muted">Resolves the topic at the current brief version. Reopen later if work continues.</p>
                </div>
                <div className="border-t border-line pt-3">
                  <button
                    className="btn btn-ghost btn-sm text-muted"
                    disabled={setStatus.isPending}
                    onClick={() => {
                      if (window.confirm('Archive this topic? It stays readable and can be reopened.')) setStatus.mutate('archive')
                    }}
                  >
                    <Archive size={12} /> Archive
                  </button>
                </div>
              </div>
            )}
          </section>

          <section className="gh-card px-5 py-5">
            <div className="mb-3 flex items-center justify-between">
              <div className="eyebrow flex items-center gap-2 !text-ink"><UserPlus size={12} /> Participants</div>
              <span className="font-mono text-[10.5px] text-faint">{topic.participants.length} + responsible</span>
            </div>
            <div className="space-y-1.5">
              {topic.participants.length === 0 && <div className="text-[12.5px] text-muted">No participants. This topic is currently a solo responsibility.</div>}
              {topic.participants.map((p) => (
                <div key={p.agent_id} className="gh-card-flat flex items-center gap-2.5 px-3 py-2.5">
                  <Avatar name={p.name} size={26} title={p.title} />
                  <div className="min-w-0 flex-1">
                    <Link to={`/agents/${p.name}`} className="mono text-[12px] font-semibold text-ink hover:text-accent">{p.name}</Link>
                    <div className="truncate text-[12px] text-muted">{p.responsibility || 'participant'}</div>
                  </div>
                  <button className="rounded p-1 text-faint transition hover:bg-accent/10 hover:text-accent-deep" title="Remove participant" disabled={removeParticipant.isPending} onClick={() => removeParticipant.mutate(p.name)}>
                    <X size={13} />
                  </button>
                </div>
              ))}
            </div>
            <form
              className="mt-3 flex flex-wrap items-center gap-2 border-t border-line pt-3"
              onSubmit={(e) => {
                e.preventDefault()
                if (partAgent) addParticipant.mutate()
              }}
            >
              <select className="select !w-[128px] !py-1.5 !text-[12px]" value={partAgent} onChange={(e) => setPartAgent(e.target.value)} aria-label="Add participant agent">
                <option value="">Add agent…</option>
                {addable.map((a) => (
                  <option key={a.id} value={a.name}>{a.name}</option>
                ))}
              </select>
              <input className="input !min-w-[110px] !flex-1 !py-1.5 !text-[12px]" placeholder="responsibility" value={partResp} onChange={(e) => setPartResp(e.target.value)} />
              <button className="btn btn-sm" type="submit" disabled={!partAgent || addParticipant.isPending}><Plus size={12} /> Add</button>
            </form>
          </section>

          <section className="gh-card px-5 py-5">
            <div className="mb-3 flex items-center justify-between">
              <div className="eyebrow flex items-center gap-2 !text-ink"><Link2 size={12} /> Links &amp; evidence</div>
              <span className="font-mono text-[10.5px] text-faint">{topic.links.length} linked</span>
            </div>
            <div className="space-y-1.5">
              {topic.links.length === 0 && <div className="text-[12.5px] text-muted">No links yet. Attach runs, artifacts, PRs or docs as evidence.</div>}
              {topic.links.map((lk) => {
                const target = linkTarget(lk.kind, lk.ref)
                return (
                  <div key={lk.id} className="gh-card-flat flex items-center gap-2.5 px-3 py-2.5">
                    <span className="tag shrink-0">{lk.kind}</span>
                    <div className="min-w-0 flex-1">
                      {target ? (
                        target.startsWith('/') ? (
                          <Link to={target} className="mono block truncate text-[12px] font-medium text-ink hover:text-accent">{lk.ref}</Link>
                        ) : (
                          <a href={target} target="_blank" rel="noreferrer noopener" className="mono inline-flex max-w-full items-center gap-1 truncate text-[12px] font-medium text-ink hover:text-accent">
                            {lk.ref} <ExternalLink size={11} className="shrink-0" />
                          </a>
                        )
                      ) : (
                        <span className="mono block truncate text-[12px] font-medium text-ink" title={lk.ref}>{shortId(lk.ref)}</span>
                      )}
                      {lk.label && <div className="truncate text-[11.5px] text-muted">{lk.label}</div>}
                    </div>
                    <button className="rounded p-1 text-faint transition hover:bg-accent/10 hover:text-accent-deep" title="Remove link" disabled={removeLink.isPending} onClick={() => removeLink.mutate(lk.id)}>
                      <Trash2 size={13} />
                    </button>
                  </div>
                )
              })}
            </div>
            <form
              className="mt-3 space-y-2 border-t border-line pt-3"
              onSubmit={(e) => {
                e.preventDefault()
                if (linkRef.trim()) addLink.mutate()
              }}
            >
              <div className="flex flex-wrap items-center gap-2">
                <select className="select !w-[110px] !py-1.5 !text-[12px]" value={linkKind} onChange={(e) => setLinkKind(e.target.value)} aria-label="Link kind">
                  {['run', 'artifact', 'url', 'pr', 'doc', 'message', 'other'].map((k) => (
                    <option key={k} value={k}>{k}</option>
                  ))}
                </select>
                <input className="input !min-w-[140px] !flex-1 !py-1.5 !text-[12px] mono" placeholder="run_… / https://… / artifact id" value={linkRef} onChange={(e) => setLinkRef(e.target.value)} />
              </div>
              <div className="flex items-center gap-2">
                <input className="input !flex-1 !py-1.5 !text-[12px]" placeholder="label (optional)" value={linkLabel} onChange={(e) => setLinkLabel(e.target.value)} />
                <button className="btn btn-sm" type="submit" disabled={!linkRef.trim() || addLink.isPending}><Plus size={12} /> Attach</button>
              </div>
            </form>
          </section>
        </div>
      </div>
    </div>
  )
}
