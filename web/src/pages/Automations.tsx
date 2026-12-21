import { useState } from 'react'
import { Link } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  CalendarClock,
  Clock,
  Copy,
  Play,
  Plus,
  Timer,
  Trash2,
  Webhook,
  X,
  Zap,
} from 'lucide-react'
import { api, get, patch, post } from '../api'
import type { Agent, Schedule, TriggerInfo, TriggerKind } from '../types'
import {
  Avatar,
  CopyButton,
  EmptyState,
  ErrorNote,
  PageHeader,
  Spinner,
  StatusStamp,
  fmtCost,
  fmtTime,
  timeAgo,
} from '../components/ui'

function ScheduleSection({ agents }: { agents: Agent[] }) {
  const qc = useQueryClient()
  const q = useQuery({ queryKey: ['schedules'], queryFn: () => get<{ schedules: Schedule[] }>('/api/v1/schedules'), refetchInterval: 5000 })
  const [showNew, setShowNew] = useState(false)
  const [name, setName] = useState('')
  const [agent, setAgent] = useState('')
  const [cron, setCron] = useState('0 9 * * 1-5')
  const [timezone, setTimezone] = useState('UTC')
  const [prompt, setPrompt] = useState('')
  const [budget, setBudget] = useState('')
  const [err, setErr] = useState('')

  const invalidate = () => {
    qc.invalidateQueries({ queryKey: ['schedules'] })
    qc.invalidateQueries({ queryKey: ['audit'] })
    qc.invalidateQueries({ queryKey: ['runs'] })
  }
  const create = useMutation({
    mutationFn: () =>
      post('/api/v1/schedules', {
        name: name.trim(),
        agent,
        cron: cron.trim(),
        timezone: timezone.trim() || 'UTC',
        prompt: prompt.trim(),
        budget_usd: budget.trim() ? Number(budget) : null,
      }),
    onSuccess: () => {
      setShowNew(false)
      setName('')
      setPrompt('')
      setBudget('')
      setErr('')
      invalidate()
    },
  })
  const toggle = useMutation({
    mutationFn: ({ id, enabled }: { id: string; enabled: boolean }) => patch(`/api/v1/schedules/${id}`, { enabled }),
    onSuccess: invalidate,
  })
  const runNow = useMutation({
    mutationFn: (id: string) => post(`/api/v1/schedules/${id}/run`),
    onSuccess: invalidate,
  })
  const remove = useMutation({
    mutationFn: (id: string) => api(`/api/v1/schedules/${id}`, { method: 'DELETE' }),
    onSuccess: invalidate,
  })
  const schedules = q.data?.schedules || []

  const submit = () => {
    if (name.trim().length < 2 || !agent || !cron.trim() || prompt.trim().length < 8) {
      setErr('Name, agent, cron expression and a prompt of at least 8 characters are required.')
      return
    }
    setErr('')
    create.mutate()
  }

  return (
    <div>
      <div className="mb-4 flex flex-wrap items-center justify-between gap-2">
        <p className="max-w-2xl text-[13px] leading-relaxed text-muted">
          A schedule fires one durable message per occurrence (keyed by schedule + scheduled time, so crashes cannot duplicate or skip it) and
          advances to the next cron time. Missed runs coalesce into a single catch-up. Runs still need an active agent and obey its charter budget.
        </p>
        <button
          className={`btn ${showNew ? '' : 'btn-accent'}`}
          onClick={() => {
            setShowNew((v) => !v)
            setErr('')
            create.reset()
            if (agents.length && !agent) setAgent(agents[0].name)
          }}
        >
          {showNew ? <X size={15} /> : <Plus size={15} />} {showNew ? 'Close' : 'New schedule'}
        </button>
      </div>

      {showNew && (
        <section className="gh-card fade-up mb-5 px-5 py-5">
          <div className="grid gap-3 sm:grid-cols-2">
            <div>
              <label className="field-label" htmlFor="sch-name">Name</label>
              <input id="sch-name" className="input" placeholder="e.g. Morning queue triage" value={name} onChange={(e) => setName(e.target.value)} />
            </div>
            <div>
              <label className="field-label" htmlFor="sch-agent">Agent</label>
              <select id="sch-agent" className="select" value={agent} onChange={(e) => setAgent(e.target.value)}>
                <option value="">Select…</option>
                {agents.map((a) => (
                  <option key={a.id} value={a.name}>{a.name} — {a.title}</option>
                ))}
              </select>
            </div>
            <div>
              <label className="field-label" htmlFor="sch-cron">Cron expression</label>
              <input id="sch-cron" className="input mono !text-[12.5px]" placeholder="0 9 * * 1-5" value={cron} onChange={(e) => setCron(e.target.value)} />
              <p className="mt-1 text-[11.5px] text-muted">Standard 5-field cron: minute hour day-of-month month day-of-week.</p>
            </div>
            <div className="grid grid-cols-2 gap-3">
              <div>
                <label className="field-label" htmlFor="sch-tz">Timezone</label>
                <input id="sch-tz" className="input mono !text-[12.5px]" placeholder="UTC" value={timezone} onChange={(e) => setTimezone(e.target.value)} />
              </div>
              <div>
                <label className="field-label" htmlFor="sch-budget">Budget cap (USD, optional)</label>
                <input id="sch-budget" className="input mono !text-[12.5px]" placeholder="charter cap" inputMode="decimal" value={budget} onChange={(e) => setBudget(e.target.value)} />
              </div>
            </div>
            <div className="sm:col-span-2">
              <label className="field-label" htmlFor="sch-prompt">Prompt sent to the agent</label>
              <textarea id="sch-prompt" className="textarea" rows={3} placeholder="What should the agent do on each occurrence? Be specific." value={prompt} onChange={(e) => setPrompt(e.target.value)} />
            </div>
          </div>
          {(err || create.error) && <div className="mt-3"><ErrorNote error={err || create.error} /></div>}
          <div className="mt-4 flex items-center gap-2">
            <button className="btn btn-accent" onClick={submit} disabled={create.isPending}>
              {create.isPending ? <Spinner size={14} /> : <Plus size={14} />} Create schedule
            </button>
            <button className="btn btn-ghost" onClick={() => setShowNew(false)}>Cancel</button>
          </div>
        </section>
      )}

      {q.isLoading ? (
        <div className="flex items-center gap-2 py-8 text-muted"><Spinner /> Loading schedules…</div>
      ) : q.error ? (
        <ErrorNote error={q.error} />
      ) : schedules.length === 0 ? (
        <EmptyState icon={<CalendarClock size={26} />} title="No schedules yet" body="Create a schedule to wake an agent on a cron cadence — daily triage, weekly reviews, periodic audits." />
      ) : (
        <div className="grid gap-4 lg:grid-cols-2">
          {schedules.map((sc) => {
            const next = new Date(sc.next_run_at).getTime()
            const soon = Number.isFinite(next) && next - Date.now() < 3600_000 * 24
            return (
              <article key={sc.id} className={`gh-card px-5 py-4 ${sc.enabled ? '' : 'opacity-80'}`}>
                <div className="flex items-start justify-between gap-3">
                  <div className="min-w-0">
                    <div className="flex flex-wrap items-center gap-2">
                      <StatusStamp status={sc.enabled ? 'active' : 'paused'} label={sc.enabled ? 'Enabled' : 'Paused'} />
                      <span className="font-mono text-[10px] text-faint">{sc.id}</span>
                    </div>
                    <h3 className="mt-2 font-display text-[21px] leading-tight text-ink">{sc.name}</h3>
                    <div className="mt-1.5 flex flex-wrap items-center gap-x-2 gap-y-1 text-[12px] text-muted">
                      <Avatar name={sc.agent_name} size={20} />
                      <Link to={`/agents/${sc.agent_name}`} className="mono font-medium text-ink hover:text-accent">{sc.agent_name}</Link>
                      {sc.budget_usd !== null && <span>· cap {fmtCost(sc.budget_usd, 2)}</span>}
                    </div>
                  </div>
                  <div className="flex shrink-0 items-center gap-1">
                    <button className="btn btn-ghost btn-sm !px-2" title="Run now" disabled={runNow.isPending} onClick={() => runNow.mutate(sc.id)}>
                      <Play size={13} />
                    </button>
                    <button className="btn btn-sm" disabled={toggle.isPending} onClick={() => toggle.mutate({ id: sc.id, enabled: !sc.enabled })}>
                      {sc.enabled ? 'Pause' : 'Resume'}
                    </button>
                    <button
                      className="btn btn-ghost btn-sm !px-2 text-accent-deep"
                      title="Delete schedule"
                      disabled={remove.isPending}
                      onClick={() => {
                        if (window.confirm(`Delete schedule "${sc.name}"? Existing runs and messages are kept.`)) remove.mutate(sc.id)
                      }}
                    >
                      <Trash2 size={13} />
                    </button>
                  </div>
                </div>
                <div className="mt-3 rounded-lg border border-line bg-paper-deep/45 px-3 py-2 font-mono text-[11.5px] text-ink-soft">
                  <span className="text-ink">{sc.cron}</span> <span className="text-muted">· {sc.timezone}</span>
                </div>
                <p className="mt-2.5 line-clamp-2 text-[12.5px] leading-relaxed text-muted">{sc.prompt}</p>
                <div className="mt-3 flex flex-wrap items-center gap-x-4 gap-y-1 border-t border-line/80 pt-2.5 font-mono text-[10.5px] text-muted">
                  <span className={soon ? 'text-accent-deep' : ''}>
                    <Clock size={10} className="mr-1 inline" /> next {fmtTime(sc.next_run_at)} ({timeAgo(sc.next_run_at).replace(' ago', '')})
                  </span>
                  <span>last {sc.last_run_at ? timeAgo(sc.last_run_at) : 'never'}</span>
                </div>
              </article>
            )
          })}
        </div>
      )}
    </div>
  )
}

const KIND_LABEL: Record<TriggerKind, string> = {
  webhook: 'Webhook (HMAC)',
  github_pull_request: 'GitHub pull request',
  github_workflow_run: 'GitHub workflow run',
}

function TriggerSection({ agents }: { agents: Agent[] }) {
  const qc = useQueryClient()
  const q = useQuery({ queryKey: ['triggers'], queryFn: () => get<{ triggers: TriggerInfo[] }>('/api/v1/triggers'), refetchInterval: 5000 })
  const [showNew, setShowNew] = useState(false)
  const [name, setName] = useState('')
  const [agent, setAgent] = useState('')
  const [kind, setKind] = useState<TriggerKind>('webhook')
  const [template, setTemplate] = useState('')
  const [repo, setRepo] = useState('')
  const [intervalS, setIntervalS] = useState('30')
  const [baseBranch, setBaseBranch] = useState('')
  const [label, setLabel] = useState('')
  const [workflow, setWorkflow] = useState('')
  const [conclusions, setConclusions] = useState('failure,timed_out')
  const [branch, setBranch] = useState('')
  const [conditions, setConditions] = useState('[]')
  const [oneShot, setOneShot] = useState(false)
  const [err, setErr] = useState('')
  const [created, setCreated] = useState<TriggerInfo | null>(null)

  const invalidate = () => {
    qc.invalidateQueries({ queryKey: ['triggers'] })
    qc.invalidateQueries({ queryKey: ['audit'] })
    qc.invalidateQueries({ queryKey: ['runs'] })
  }
  const create = useMutation({
    mutationFn: (payload: Record<string, unknown>) => post<TriggerInfo>('/api/v1/triggers', payload),
    onSuccess: (t) => {
      setShowNew(false)
      setErr('')
      setCreated(t.kind === 'webhook' ? t : null)
      invalidate()
    },
  })
  const toggle = useMutation({
    mutationFn: ({ id, enabled }: { id: string; enabled: boolean }) => patch(`/api/v1/triggers/${id}`, { enabled }),
    onSuccess: invalidate,
  })
  const remove = useMutation({
    mutationFn: (id: string) => api(`/api/v1/triggers/${id}`, { method: 'DELETE' }),
    onSuccess: invalidate,
  })
  const triggers = q.data?.triggers || []

  const buildConfig = (): { config?: Record<string, unknown>; error?: string } => {
    if (kind === 'webhook') {
      try {
        const parsed = JSON.parse(conditions.trim() || '[]')
        if (!Array.isArray(parsed)) return { error: 'Conditions must be a JSON array like [{"path":"action","equals":"opened"}].' }
        return { config: { conditions: parsed } }
      } catch {
        return { error: 'Conditions must be valid JSON.' }
      }
    }
    const base: Record<string, unknown> = { repo: repo.trim(), interval_s: Number(intervalS) || 30 }
    if (!/^[A-Za-z0-9_.-]+\/[A-Za-z0-9_.-]+$/.test(repo.trim())) return { error: 'Repository must look like owner/name.' }
    if (kind === 'github_pull_request') {
      if (baseBranch.trim()) base.base_branch = baseBranch.trim()
      if (label.trim()) base.label = label.trim()
    } else {
      if (workflow.trim()) base.workflow = workflow.trim()
      if (branch.trim()) base.branch = branch.trim()
      base.conclusions = conclusions.split(',').map((c) => c.trim()).filter(Boolean)
    }
    return { config: base }
  }
  const submit = () => {
    if (name.trim().length < 2 || !agent || template.trim().length < 1) {
      setErr('Name, agent and a prompt template are required.')
      return
    }
    const built = buildConfig()
    if (built.error) {
      setErr(built.error)
      return
    }
    setErr('')
    create.mutate({ name: name.trim(), agent, kind, config: built.config, prompt_template: template.trim(), one_shot: oneShot })
  }

  return (
    <div>
      <div className="mb-4 flex flex-wrap items-center justify-between gap-2">
        <p className="max-w-2xl text-[13px] leading-relaxed text-muted">
          Triggers turn inbound events into durable agent messages. Webhooks are HMAC-SHA256 signed and deduplicated by delivery id; GitHub
          triggers poll on an interval and baseline existing items on first poll so enabling one never floods the office.
        </p>
        <button
          className={`btn ${showNew ? '' : 'btn-accent'}`}
          onClick={() => {
            setShowNew((v) => !v)
            setErr('')
            setCreated(null)
            create.reset()
            if (agents.length && !agent) setAgent(agents[0].name)
          }}
        >
          {showNew ? <X size={15} /> : <Plus size={15} />} {showNew ? 'Close' : 'New trigger'}
        </button>
      </div>

      {created && (
        <section className="gh-card fade-up mb-5 border-green/60 px-5 py-4">
          <div className="flex items-start justify-between gap-3">
            <div>
              <div className="eyebrow mb-1 !text-green">Webhook ready · {created.name}</div>
              <div className="text-[13px] leading-relaxed text-ink-soft">
                Send a JSON <span className="mono">POST</span> to{' '}
                <span className="mono text-ink">{window.location.origin}{created.webhook_path}</span> with header{' '}
                <span className="mono">X-Guildhouse-Signature: sha256=&lt;hex hmac_sha256(secret, raw_body)&gt;</span> and an optional{' '}
                <span className="mono">X-Guildhouse-Delivery</span> id for retry dedupe.
              </div>
              <div className="mt-2 flex flex-wrap items-center gap-2">
                <span className="tag !border-ink"><Webhook size={11} /> {created.webhook_path}</span>
                <span className="tag !border-amber/60 !text-amber">secret: {created.secret}</span>
                <CopyButton text={created.secret} label="Copy secret" />
                <CopyButton text={window.location.origin + created.webhook_path} label="Copy URL" />
              </div>
            </div>
            <button className="btn btn-ghost btn-sm !px-2" onClick={() => setCreated(null)} aria-label="Dismiss"><X size={14} /></button>
          </div>
        </section>
      )}

      {showNew && (
        <section className="gh-card fade-up mb-5 px-5 py-5">
          <div className="grid gap-3 sm:grid-cols-2">
            <div>
              <label className="field-label" htmlFor="trg-name">Name</label>
              <input id="trg-name" className="input" placeholder="e.g. PR needs review" value={name} onChange={(e) => setName(e.target.value)} />
            </div>
            <div>
              <label className="field-label" htmlFor="trg-agent">Agent</label>
              <select id="trg-agent" className="select" value={agent} onChange={(e) => setAgent(e.target.value)}>
                <option value="">Select…</option>
                {agents.map((a) => (
                  <option key={a.id} value={a.name}>{a.name} — {a.title}</option>
                ))}
              </select>
            </div>
            <div>
              <label className="field-label" htmlFor="trg-kind">Kind</label>
              <select id="trg-kind" className="select" value={kind} onChange={(e) => setKind(e.target.value as TriggerKind)}>
                {(Object.keys(KIND_LABEL) as TriggerKind[]).map((k) => (
                  <option key={k} value={k}>{KIND_LABEL[k]}</option>
                ))}
              </select>
            </div>
            <div className="flex items-end pb-2.5">
              <label className="flex cursor-pointer items-center gap-2 text-[12.5px] text-ink-soft">
                <input type="checkbox" className="accent-[#181511]" checked={oneShot} onChange={(e) => setOneShot(e.target.checked)} /> one-shot (disable after first fire)
              </label>
            </div>

            {kind === 'webhook' ? (
              <div className="sm:col-span-2">
                <label className="field-label" htmlFor="trg-cond">Conditions (JSON array, optional)</label>
                <textarea id="trg-cond" className="textarea mono !text-[12px]" rows={2} placeholder='[{"path":"action","equals":"deploy_failed"},{"path":"env","in":["prod"]}]' value={conditions} onChange={(e) => setConditions(e.target.value)} />
                <p className="mt-1 text-[11.5px] text-muted">All conditions must match. Operators: equals, in, exists. Empty array matches every signed payload.</p>
              </div>
            ) : (
              <>
                <div>
                  <label className="field-label" htmlFor="trg-repo">Repository</label>
                  <input id="trg-repo" className="input mono !text-[12.5px]" placeholder="owner/name" value={repo} onChange={(e) => setRepo(e.target.value)} />
                </div>
                <div>
                  <label className="field-label" htmlFor="trg-interval">Poll interval (seconds)</label>
                  <input id="trg-interval" className="input mono !text-[12.5px]" type="number" min={1} max={3600} value={intervalS} onChange={(e) => setIntervalS(e.target.value)} />
                </div>
                {kind === 'github_pull_request' ? (
                  <>
                    <div>
                      <label className="field-label" htmlFor="trg-base">Base branch filter (optional)</label>
                      <input id="trg-base" className="input mono !text-[12.5px]" placeholder="main" value={baseBranch} onChange={(e) => setBaseBranch(e.target.value)} />
                    </div>
                    <div>
                      <label className="field-label" htmlFor="trg-label">Required label (optional)</label>
                      <input id="trg-label" className="input mono !text-[12.5px]" placeholder="review-me" value={label} onChange={(e) => setLabel(e.target.value)} />
                    </div>
                  </>
                ) : (
                  <>
                    <div>
                      <label className="field-label" htmlFor="trg-workflow">Workflow name or path (optional)</label>
                      <input id="trg-workflow" className="input mono !text-[12.5px]" placeholder="ci.yml or CI" value={workflow} onChange={(e) => setWorkflow(e.target.value)} />
                    </div>
                    <div>
                      <label className="field-label" htmlFor="trg-branch">Branch filter (optional)</label>
                      <input id="trg-branch" className="input mono !text-[12.5px]" placeholder="main" value={branch} onChange={(e) => setBranch(e.target.value)} />
                    </div>
                    <div className="sm:col-span-2">
                      <label className="field-label" htmlFor="trg-concl">Conclusions (comma-separated)</label>
                      <input id="trg-concl" className="input mono !text-[12.5px]" placeholder="failure,timed_out" value={conclusions} onChange={(e) => setConclusions(e.target.value)} />
                    </div>
                  </>
                )}
                <div className="sm:col-span-2 text-[11.5px] leading-relaxed text-muted">
                  Uses <span className="mono">GITHUB_TOKEN</span> from the server environment if present (public repos work unauthenticated with tighter
                  rate limits). The first poll records a baseline; only new or updated items fire.
                </div>
              </>
            )}

            <div className="sm:col-span-2">
              <label className="field-label" htmlFor="trg-template">Prompt template</label>
              <textarea
                id="trg-template"
                className="textarea mono !text-[12px]"
                rows={3}
                placeholder={kind === 'webhook' ? 'Deployment failed in {env} for {service}. Run: {run_url}' : kind === 'github_pull_request' ? 'Review PR #{number}: {title} by {author} ({head} -> {base}) {url}' : 'Workflow {workflow} on {branch} finished with {conclusion}. See {url}'}
                value={template}
                onChange={(e) => setTemplate(e.target.value)}
              />
              <p className="mt-1 text-[11.5px] text-muted">Placeholders use dotted fields from the payload (e.g. <span className="mono">{'{actor.login}'}</span>) or <span className="mono">{'{payload}'}</span> for the whole JSON.</p>
            </div>
          </div>
          {(err || create.error) && <div className="mt-3"><ErrorNote error={err || create.error} /></div>}
          <div className="mt-4 flex items-center gap-2">
            <button className="btn btn-accent" onClick={submit} disabled={create.isPending}>
              {create.isPending ? <Spinner size={14} /> : <Zap size={14} />} Create trigger
            </button>
            <button className="btn btn-ghost" onClick={() => setShowNew(false)}>Cancel</button>
          </div>
        </section>
      )}

      {q.isLoading ? (
        <div className="flex items-center gap-2 py-8 text-muted"><Spinner /> Loading triggers…</div>
      ) : q.error ? (
        <ErrorNote error={q.error} />
      ) : triggers.length === 0 ? (
        <EmptyState icon={<Webhook size={26} />} title="No triggers yet" body="Add a signed webhook for your CI or alerting system, or poll a GitHub repository for pull requests and workflow runs." />
      ) : (
        <div className="grid gap-4 lg:grid-cols-2">
          {triggers.map((t) => (
            <article key={t.id} className={`gh-card px-5 py-4 ${t.enabled ? '' : 'opacity-80'}`}>
              <div className="flex items-start justify-between gap-3">
                <div className="min-w-0">
                  <div className="flex flex-wrap items-center gap-2">
                    <StatusStamp status={t.enabled ? 'active' : 'paused'} label={t.enabled ? 'Enabled' : 'Paused'} />
                    <span className="tag">{KIND_LABEL[t.kind]}</span>
                    {t.one_shot && <span className="tag !border-amber/60 !text-amber">one-shot</span>}
                    <span className="font-mono text-[10px] text-faint">{t.id}</span>
                  </div>
                  <h3 className="mt-2 font-display text-[21px] leading-tight text-ink">{t.name}</h3>
                  <div className="mt-1.5 flex flex-wrap items-center gap-x-2 gap-y-1 text-[12px] text-muted">
                    <Avatar name={t.agent_name} size={20} />
                    <Link to={`/agents/${t.agent_name}`} className="mono font-medium text-ink hover:text-accent">{t.agent_name}</Link>
                    <span>· fires {t.fire_count} · last {t.last_fired_at ? timeAgo(t.last_fired_at) : 'never'}</span>
                  </div>
                </div>
                <div className="flex shrink-0 items-center gap-1">
                  <button className="btn btn-sm" disabled={toggle.isPending} onClick={() => toggle.mutate({ id: t.id, enabled: !t.enabled })}>
                    {t.enabled ? 'Disable' : 'Enable'}
                  </button>
                  <button
                    className="btn btn-ghost btn-sm !px-2 text-accent-deep"
                    title="Delete trigger"
                    disabled={remove.isPending}
                    onClick={() => {
                      if (window.confirm(`Delete trigger "${t.name}"?`)) remove.mutate(t.id)
                    }}
                  >
                    <Trash2 size={13} />
                  </button>
                </div>
              </div>

              <div className="mt-3 rounded-lg border border-line bg-paper-deep/45 px-3 py-2 font-mono text-[11px] leading-relaxed text-muted">
                {t.kind === 'webhook' ? (
                  <>
                    <div>POST <span className="text-ink">{window.location.origin}{t.webhook_path}</span></div>
                    <div>conditions: <span className="text-ink-soft">{JSON.stringify(t.config.conditions || [])}</span></div>
                    <div className="mt-1 flex flex-wrap items-center gap-2">
                      <span className="text-amber">secret {t.secret.slice(0, 8)}…</span>
                      <CopyButton text={t.secret} label="Copy secret" />
                      <CopyButton text={window.location.origin + t.webhook_path} label="Copy URL" />
                    </div>
                  </>
                ) : (
                  <>
                    <div><span className="text-ink">{t.config.repo}</span> · every {t.config.interval_s}s · {t.kind === 'github_pull_request' ? `PR filter${t.config.base_branch ? ` base=${t.config.base_branch}` : ''}${t.config.label ? ` label=${t.config.label}` : ''}` : `workflow=${t.config.workflow || 'any'} conclusions=${(t.config.conclusions || []).join(',')}`}</div>
                    <div>seeded {Object.keys(t.state.seen || {}).length} item(s) · last poll {t.state.last_poll_at ? timeAgo(t.state.last_poll_at) : 'pending'}</div>
                  </>
                )}
              </div>
              {t.state?.last_error && (
                <div className="mt-2 rounded-lg border border-accent/40 bg-accent/6 px-3 py-2 font-mono text-[11px] text-accent-deep">last poll error: {t.state.last_error}</div>
              )}
              <p className="mt-2.5 line-clamp-2 font-mono text-[11.5px] leading-relaxed text-muted">{t.prompt_template}</p>
              {!t.enabled && t.one_shot && t.fire_count > 0 && (
                <div className="mt-2 text-[11.5px] text-muted">One-shot trigger already fired. Enable it again to accept a new event.</div>
              )}
            </article>
          ))}
        </div>
      )}
    </div>
  )
}

export default function Automations() {
  const [tab, setTab] = useState<'schedules' | 'triggers'>('schedules')
  const agentsQ = useQuery({ queryKey: ['agents'], queryFn: () => get<{ agents: Agent[] }>('/api/v1/agents') })
  const agents = agentsQ.data?.agents || []
  return (
    <div>
      <PageHeader
        eyebrow="Automations"
        title={
          <>
            Scheduled work and <span className="display-italic text-accent">inbound triggers.</span>
          </>
        }
        lede="Wake long-lived agents on a cadence or from signed external events. Every occurrence becomes one durable message with an idempotency key; nothing fires twice, and every run still passes through charters, budgets, approvals and receipts."
        actions={
          <div className="flex items-center gap-1.5 rounded-xl border border-ink/20 bg-card p-1">
            <button className={`btn btn-sm ${tab === 'schedules' ? 'btn-ink' : 'btn-ghost'}`} onClick={() => setTab('schedules')}>
              <CalendarClock size={13} /> Schedules
            </button>
            <button className={`btn btn-sm ${tab === 'triggers' ? 'btn-ink' : 'btn-ghost'}`} onClick={() => setTab('triggers')}>
              <Webhook size={13} /> Triggers
            </button>
          </div>
        }
      />
      {tab === 'schedules' ? <ScheduleSection agents={agents} /> : <TriggerSection agents={agents} />}
      <div className="mt-6 flex items-center gap-2 font-mono text-[10.5px] text-faint">
        <Timer size={12} /> Occurrence keys: schedule:&lt;id&gt;:&lt;scheduled_at&gt; · trigger:&lt;id&gt;:&lt;delivery&gt; — durably unique in the message ledger.
      </div>
    </div>
  )
}
