import { useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { ArrowUpRight, Clock, ListTodo, Plus, Users, X } from 'lucide-react'
import { get, post } from '../api'
import type { Agent, TopicSummary } from '../types'
import {
  Avatar,
  EmptyState,
  ErrorNote,
  PageHeader,
  Spinner,
  StatusStamp,
  timeAgo,
} from '../components/ui'

const FILTERS = [
  { value: '', label: 'All' },
  { value: 'active', label: 'Active' },
  { value: 'waiting', label: 'Waiting' },
  { value: 'resolved', label: 'Resolved' },
  { value: 'archived', label: 'Archived' },
]

export default function Topics() {
  const navigate = useNavigate()
  const qc = useQueryClient()
  const [filter, setFilter] = useState('')
  const [showNew, setShowNew] = useState(false)
  const [title, setTitle] = useState('')
  const [purpose, setPurpose] = useState('')
  const [completion, setCompletion] = useState('')
  const [responsible, setResponsible] = useState('')
  const [summary, setSummary] = useState('')
  const [participants, setParticipants] = useState<{ agent: string; responsibility: string }[]>([])
  const [localError, setLocalError] = useState('')

  const q = useQuery({
    queryKey: ['topics', filter],
    queryFn: () => get<{ topics: TopicSummary[] }>('/api/v1/topics', { status: filter || undefined, limit: 100 }),
    refetchInterval: 5000,
  })
  const agentsQ = useQuery({ queryKey: ['agents'], queryFn: () => get<{ agents: Agent[] }>('/api/v1/agents') })
  const agents = agentsQ.data?.agents || []

  const create = useMutation({
    mutationFn: () =>
      post<TopicSummary>('/api/v1/topics', {
        title: title.trim(),
        purpose: purpose.trim(),
        completion_boundary: completion.trim(),
        responsible,
        summary: undefined,
        participants,
        brief: { summary: summary.trim() },
      }),
    onSuccess: (t) => {
      qc.invalidateQueries({ queryKey: ['topics'] })
      navigate(`/topics/${t.id}`)
    },
  })

  const topics = q.data?.topics || []
  const toggleParticipant = (name: string) => {
    setParticipants((prev) => (prev.some((p) => p.agent === name) ? prev.filter((p) => p.agent !== name) : [...prev, { agent: name, responsibility: '' }]))
  }
  const reset = () => {
    setTitle('')
    setPurpose('')
    setCompletion('')
    setResponsible('')
    setSummary('')
    setParticipants([])
    setLocalError('')
    create.reset()
  }
  const submit = () => {
    if (title.trim().length < 3 || purpose.trim().length < 3 || completion.trim().length < 3 || !responsible) {
      setLocalError('Title, purpose, completion boundary and a responsible agent are required.')
      return
    }
    setLocalError('')
    create.mutate()
  }

  return (
    <div>
      <PageHeader
        eyebrow="Topics"
        title={
          <>
            Work that outlives <span className="display-italic text-accent">a single run.</span>
          </>
        }
        lede="A Topic is a thin, durable coordination record: one responsible agent, a few participants, a versioned brief, what it is waiting on, evidence links and a causal activity log. Topics execute nothing — runs do."
        actions={
          <button
            className={`btn ${showNew ? '' : 'btn-accent'}`}
            onClick={() => {
              setShowNew((v) => !v)
              reset()
              if (agents.length && !responsible) setResponsible(agents[0].name)
            }}
          >
            {showNew ? <X size={15} /> : <Plus size={15} />} {showNew ? 'Close' : 'New topic'}
          </button>
        }
      />

      {showNew && (
        <section className="gh-card fade-up mb-6 px-5 py-5 sm:px-6">
          <div className="mb-4">
            <div className="eyebrow mb-1">Open a coordination record</div>
            <h2 className="font-display text-[24px] text-ink">New topic</h2>
          </div>
          <div className="grid gap-3 sm:grid-cols-2">
            <div className="sm:col-span-2">
              <label className="field-label" htmlFor="tp-title">Title</label>
              <input id="tp-title" className="input" placeholder="e.g. Release 0.2 readiness" value={title} onChange={(e) => setTitle(e.target.value)} />
            </div>
            <div>
              <label className="field-label" htmlFor="tp-purpose">Purpose</label>
              <input id="tp-purpose" className="input" placeholder="Why does this topic exist?" value={purpose} onChange={(e) => setPurpose(e.target.value)} />
            </div>
            <div>
              <label className="field-label" htmlFor="tp-completion">Completion boundary</label>
              <input id="tp-completion" className="input" placeholder="What counts as done?" value={completion} onChange={(e) => setCompletion(e.target.value)} />
            </div>
            <div>
              <label className="field-label" htmlFor="tp-resp">Responsible agent</label>
              <select id="tp-resp" className="select" value={responsible} onChange={(e) => { setResponsible(e.target.value); setParticipants((p) => p.filter((x) => x.agent !== e.target.value)) }}>
                <option value="">Select…</option>
                {agents.map((a) => (
                  <option key={a.id} value={a.name}>{a.name} — {a.title}</option>
                ))}
              </select>
            </div>
            <div>
              <label className="field-label" htmlFor="tp-summary">Initial brief summary (v1)</label>
              <input id="tp-summary" className="input" placeholder="Where things stand right now" value={summary} onChange={(e) => setSummary(e.target.value)} />
            </div>
          </div>
          <div className="mt-3">
            <div className="field-label">Participants</div>
            <div className="flex flex-wrap gap-1.5">
              {agents.filter((a) => a.name !== responsible).map((a) => {
                const on = participants.some((p) => p.agent === a.name)
                return (
                  <button key={a.id} type="button" onClick={() => toggleParticipant(a.name)} className={`btn btn-sm ${on ? 'btn-ink' : ''}`}>
                    {on ? '✓' : '+'} {a.name}
                  </button>
                )
              })}
            </div>
            {participants.length > 0 && (
              <div className="mt-2.5 grid gap-2 sm:grid-cols-2">
                {participants.map((p) => (
                  <div key={p.agent} className="flex items-center gap-2 rounded-lg border border-line bg-card px-2.5 py-1.5">
                    <span className="mono w-[92px] shrink-0 text-[12px] font-semibold text-ink">{p.agent}</span>
                    <input
                      className="input !py-1 !text-[12px]"
                      placeholder="responsibility (optional)"
                      value={p.responsibility}
                      onChange={(e) => setParticipants((prev) => prev.map((x) => (x.agent === p.agent ? { ...x, responsibility: e.target.value } : x)))}
                    />
                  </div>
                ))}
              </div>
            )}
          </div>
          {(localError || create.error) && <div className="mt-3"><ErrorNote error={localError || create.error} /></div>}
          <div className="mt-4 flex items-center gap-2">
            <button className="btn btn-accent" onClick={submit} disabled={create.isPending}>
              {create.isPending ? <Spinner size={14} /> : <Plus size={14} />} Create topic
            </button>
            <button className="btn btn-ghost" onClick={() => { setShowNew(false); reset() }}>Cancel</button>
          </div>
        </section>
      )}

      <div className="mb-4 flex flex-wrap items-center gap-1.5">
        {FILTERS.map((f) => (
          <button key={f.value} className={`btn btn-sm ${filter === f.value ? 'btn-ink' : 'btn-ghost'}`} onClick={() => setFilter(f.value)}>
            {f.label}
          </button>
        ))}
        <span className="ml-auto font-mono text-[11px] text-muted">{topics.length} topic{topics.length === 1 ? '' : 's'}</span>
      </div>

      {q.isLoading ? (
        <div className="flex items-center gap-2 py-10 text-muted"><Spinner /> Loading topics…</div>
      ) : q.error ? (
        <ErrorNote error={q.error} />
      ) : topics.length === 0 ? (
        <EmptyState
          icon={<ListTodo size={26} />}
          title={filter ? 'No topics with that status' : 'No topics yet'}
          body="Use a topic when work spans multiple runs or days and several agents need to share the current conclusion without sharing each other's context."
          action={!filter ? <button className="btn btn-accent" onClick={() => setShowNew(true)}><Plus size={14} /> New topic</button> : undefined}
        />
      ) : (
        <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-3">
          {topics.map((t) => (
            <Link
              key={t.id}
              to={`/topics/${t.id}`}
              className="gh-card group flex flex-col px-4 py-4 transition hover:-translate-y-0.5 hover:shadow-[5px_5px_0_0_rgba(24,21,17,0.9)]"
            >
              <div className="flex items-center justify-between gap-2">
                <StatusStamp status={t.status} />
                <span className="font-mono text-[10px] text-faint">{t.id}</span>
              </div>
              <h3 className="mt-3 font-display text-[21px] leading-[1.12] text-ink">{t.title}</h3>
              <p className="mt-1.5 line-clamp-2 text-[12.5px] leading-relaxed text-muted">{t.purpose}</p>
              {t.brief_summary && <p className="mt-2.5 line-clamp-3 border-l-2 border-accent/60 pl-2.5 text-[12.5px] leading-relaxed text-ink-soft">{t.brief_summary}</p>}
              {t.waiting_on && (
                <div className="mt-2.5 flex items-start gap-1.5 text-[12px] text-amber">
                  <Clock size={12} className="mt-0.5 shrink-0" />
                  <span className="line-clamp-1">Waiting on: {t.waiting_on}</span>
                </div>
              )}
              <div className="mt-auto pt-3.5">
                <div className="flex items-center gap-2 border-t border-line/80 pt-3">
                  <Avatar name={t.responsible_name} size={24} title={t.responsible_title} />
                  <span className="mono text-[11.5px] font-medium text-ink">{t.responsible_name}</span>
                  <span className="ml-auto inline-flex items-center gap-1 font-mono text-[10.5px] text-muted">
                    <Users size={11} /> {t.participant_count} · v{t.brief_version}
                  </span>
                </div>
                <div className="mt-2 flex items-center justify-between font-mono text-[10px] text-faint">
                  <span>{t.result_ready_version ? `result ready v${t.result_ready_version}` : `${t.activity_count} entries`}</span>
                  <span className="inline-flex items-center gap-1 transition group-hover:text-accent">
                    {timeAgo(t.updated_at)} <ArrowUpRight size={11} />
                  </span>
                </div>
              </div>
            </Link>
          ))}
        </div>
      )}
    </div>
  )
}
