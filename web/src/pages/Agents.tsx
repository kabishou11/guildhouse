import { useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { ArrowUpRight, Plus, Users, X } from 'lucide-react'
import { get, post } from '../api'
import type { Agent, ConfigInfo } from '../types'
import CharterForm from '../components/CharterForm'
import {
  Avatar,
  EmptyState,
  ErrorNote,
  PageHeader,
  Spinner,
  StatusStamp,
  fmtCost,
  timeAgo,
} from '../components/ui'

export default function Agents() {
  const navigate = useNavigate()
  const qc = useQueryClient()
  const [showNew, setShowNew] = useState(false)
  const [name, setName] = useState('')
  const [title, setTitle] = useState('')
  const [localError, setLocalError] = useState('')

  const q = useQuery({ queryKey: ['agents'], queryFn: () => get<{ agents: Agent[] }>('/api/v1/agents') })
  const cfg = useQuery({ queryKey: ['config'], queryFn: () => get<ConfigInfo>('/api/v1/config'), staleTime: 60000 })
  const create = useMutation({
    mutationFn: (charter: Record<string, unknown>) =>
      post<Agent>('/api/v1/agents', { name: name.trim().toLowerCase(), title: title.trim() || undefined, charter }),
    onSuccess: (agent) => {
      qc.invalidateQueries({ queryKey: ['agents'] })
      qc.invalidateQueries({ queryKey: ['overview'] })
      qc.invalidateQueries({ queryKey: ['org'] })
      navigate(`/agents/${agent.name}`)
    },
  })

  const agents = q.data?.agents || []
  const modelOptions = Array.from(new Set((cfg.data?.providers || []).flatMap((p) => p.models)))
  const resetForm = () => {
    setName('')
    setTitle('')
    setLocalError('')
    create.reset()
  }

  return (
    <div>
      <PageHeader
        eyebrow="Agents"
        title={
          <>
            A roster of <span className="display-italic text-accent">long-lived specialists.</span>
          </>
        }
        lede="Each agent holds a durable name, a versioned charter and a narrow scope. Amend the charter when the job changes — old runs keep the version they started under."
        actions={
          <button
            className={`btn ${showNew ? '' : 'btn-accent'}`}
            onClick={() => {
              setShowNew((v) => !v)
              resetForm()
            }}
          >
            {showNew ? <X size={15} /> : <Plus size={15} />} {showNew ? 'Close' : 'New agent'}
          </button>
        }
      />

      {showNew && (
        <section className="gh-card fade-up mb-7 px-5 py-5 sm:px-6">
          <div className="mb-5 flex items-start justify-between gap-4">
            <div>
              <div className="eyebrow mb-1">Establish a new office</div>
              <h2 className="font-display text-[24px] leading-tight text-ink">Charter an agent</h2>
              <p className="mt-1 text-[13px] text-muted">Start from a template or write the charter yourself. The charter is version 1 and immutable; later amendments become version 2, 3, …</p>
            </div>
          </div>
          <div className="mb-5 grid gap-3 sm:grid-cols-2">
            <div>
              <label className="field-label" htmlFor="new-agent-name">Agent name (slug)</label>
              <input id="new-agent-name" className="input mono !text-[13px]" placeholder="e.g. reviewer" value={name} onChange={(e) => setName(e.target.value.replace(/\s+/g, '-'))} />
              <p className="mt-1 text-[11.5px] text-muted">Lowercase letters, digits and dashes. Used in CLI, API, MCP and delegation roles.</p>
            </div>
            <div>
              <label className="field-label" htmlFor="new-agent-title">Display title</label>
              <input id="new-agent-title" className="input" placeholder="e.g. Security Reviewer" value={title} onChange={(e) => setTitle(e.target.value)} />
              <p className="mt-1 text-[11.5px] text-muted">Shown in the roster and timeline. Defaults to the start of the identity.</p>
            </div>
          </div>
          <CharterForm
            presets
            agentNames={agents.map((a) => a.name)}
            modelOptions={modelOptions}
            submitLabel="Charter agent"
            submitting={create.isPending}
            error={localError || create.error}
            onCancel={() => {
              setShowNew(false)
              resetForm()
            }}
            onSubmit={(charter) => {
              setLocalError('')
              if (!name.trim()) {
                setLocalError('Agent name is required.')
                return
              }
              create.mutate(charter)
            }}
          />
        </section>
      )}

      {q.isLoading ? (
        <div className="flex items-center gap-2 py-12 text-muted"><Spinner /> Reading the roster…</div>
      ) : q.error ? (
        <ErrorNote error={q.error} />
      ) : agents.length === 0 ? (
        <EmptyState
          icon={<Users size={28} />}
          title="The roster is empty"
          body="Charter your first long-lived agent, or run `guild demo` to seed a ready-made three-agent review team."
          action={
            <button className="btn btn-accent" onClick={() => setShowNew(true)}>
              <Plus size={15} /> Charter the first agent
            </button>
          }
        />
      ) : (
        <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-3">
          {agents.map((a) => (
            <Link
              key={a.id}
              to={`/agents/${a.name}`}
              className={`gh-card group flex flex-col px-4.5 py-4.5 transition hover:-translate-y-0.5 hover:shadow-[5px_5px_0_0_rgba(24,21,17,0.9)] ${a.status === 'paused' ? 'opacity-75' : ''}`}
              style={{ padding: 18 }}
            >
              <div className="flex items-start gap-3">
                <Avatar name={a.name} size={40} title={a.title} />
                <div className="min-w-0 flex-1">
                  <div className="flex items-center justify-between gap-2">
                    <span className="mono text-[14px] font-semibold text-ink">{a.name}</span>
                    <StatusStamp status={a.status} />
                  </div>
                  <div className="mt-0.5 truncate text-[13px] text-muted">{a.title}</div>
                </div>
              </div>
              <p className="mt-3.5 line-clamp-3 text-[13px] leading-relaxed text-ink-soft">{a.charter.identity}</p>
              <div className="mt-3 space-y-1.5 text-[12px] text-muted">
                <div className="truncate"><span className="eyebrow mr-2 !text-[9.5px]">domain</span>{a.charter.domain}</div>
                <div className="truncate"><span className="eyebrow mr-2 !text-[9.5px]">model</span><span className="mono text-[11.5px] text-ink-soft">{a.charter.model}</span></div>
              </div>
              <div className="mt-3 flex min-h-[24px] flex-wrap gap-1.5">
                {a.charter.delegates.roles.length > 0 ? (
                  a.charter.delegates.roles.map((r) => (
                    <span key={r} className="tag">→ {r}</span>
                  ))
                ) : (
                  <span className="tag !border-line !text-faint">no delegates</span>
                )}
              </div>
              <div className="mt-3.5 flex items-center justify-between border-t border-line/80 pt-3 font-mono text-[10.5px] text-muted">
                <span>
                  v{a.version} · {a.stats.runs_total} run{a.stats.runs_total === 1 ? '' : 's'} · {fmtCost(a.stats.spend_usd)}
                </span>
                <span className="inline-flex items-center gap-1 transition group-hover:text-accent">
                  {a.stats.runs_active > 0 ? `${a.stats.runs_active} active` : timeAgo(a.updated_at)} <ArrowUpRight size={12} />
                </span>
              </div>
              {a.stats.runs_active > 0 && (
                <div className="mt-2 flex items-center gap-2 font-mono text-[10.5px] uppercase tracking-wider text-accent">
                  <span className="pulse-dot !h-1.5 !w-1.5" /> working now
                </div>
              )}
            </Link>
          ))}
        </div>
      )}
    </div>
  )
}
