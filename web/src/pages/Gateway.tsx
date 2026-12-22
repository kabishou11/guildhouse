import { useState } from 'react'
import { Link } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { KeyRound, Plus, Route, ShieldCheck, Trash2, X } from 'lucide-react'
import { api, get, patch, post } from '../api'
import type { Agent, GatewayCall, GatewayKey, GatewayKeyCreated, GatewayThread } from '../types'
import {
  Avatar,
  CopyButton,
  EmptyState,
  ErrorNote,
  PageHeader,
  SectionTitle,
  Spinner,
  StatusStamp,
  fmtCost,
  fmtTime,
  shortId,
  timeAgo,
} from '../components/ui'

function parseNumber(raw: string): number | null {
  if (!raw.trim()) return null
  return Number(raw)
}

function validateLimits(budget: string, spend: string, wait: string, rate: string): string | null {
  for (const [label, raw] of [
    ['Max budget', budget],
    ['Max spend', spend],
    ['Max wait', wait],
  ] as const) {
    if (raw.trim() && (!Number.isFinite(Number(raw)) || Number(raw) <= 0)) {
      return `${label} must be a positive number (or leave it empty).`
    }
  }
  if (wait.trim() && Number(wait) > 600) return 'Max wait must be at most 600 seconds.'
  if (rate.trim() && (!Number.isInteger(Number(rate)) || Number(rate) < 1 || Number(rate) > 600)) {
    return 'Rate limit must be a whole number between 1 and 600 requests per minute.'
  }
  return null
}

function KeyLimits({ k }: { k: GatewayKey }) {
  const pct = k.max_spend_usd ? Math.min(100, (k.spend_usd / k.max_spend_usd) * 100) : 0
  return (
    <>
      <div className="mt-3 grid grid-cols-3 gap-2">
        <div className="rounded-lg border border-line bg-paper-deep/40 px-3 py-2">
          <div className="font-mono text-[9px] uppercase tracking-widest text-faint">Calls</div>
          <div className="mt-0.5 font-display text-[19px] leading-none text-ink">{k.calls_total}</div>
        </div>
        <div className="rounded-lg border border-line bg-paper-deep/40 px-3 py-2">
          <div className="font-mono text-[9px] uppercase tracking-widest text-faint">Spend</div>
          <div className="mt-0.5 font-display text-[19px] leading-none text-ink">
            {fmtCost(k.spend_usd)}
            {k.max_spend_usd !== null && <span className="font-sans text-[11px] font-medium text-muted"> / {fmtCost(k.max_spend_usd, 2)}</span>}
          </div>
        </div>
        <div className="rounded-lg border border-line bg-paper-deep/40 px-3 py-2">
          <div className="font-mono text-[9px] uppercase tracking-widest text-faint">Rate</div>
          <div className="mt-0.5 font-display text-[19px] leading-none text-ink">
            {k.rate_limit_rpm !== null ? `${k.rate_limit_rpm}/min` : <span className="font-sans text-[13px] font-medium text-muted">unlimited</span>}
          </div>
        </div>
      </div>
      {k.max_spend_usd !== null && (
        <div className="mt-2 h-1.5 overflow-hidden rounded-full bg-ink/10" title={`${pct.toFixed(0)}% of lifetime ceiling used`}>
          <div className={`h-full ${k.spend_usd >= k.max_spend_usd ? 'bg-accent' : 'bg-ink/60'}`} style={{ width: `${pct}%` }} />
        </div>
      )}
      <div className="mt-2.5 flex flex-wrap gap-1.5 font-mono text-[10.5px] text-muted">
        <span className="rounded-full border border-line px-2 py-0.5">
          {k.max_budget_usd !== null ? `per-call ≤ ${fmtCost(k.max_budget_usd, 2)}` : 'per-call: charter cap'}
        </span>
        <span className="rounded-full border border-line px-2 py-0.5">
          {k.max_wait_s !== null ? `wait ≤ ${k.max_wait_s}s` : 'wait: default'}
        </span>
        <span className="rounded-full border border-line px-2 py-0.5">
          agents: {k.allowed_agents.length ? k.allowed_agents.join(', ') : 'all'}
        </span>
      </div>
    </>
  )
}

export default function Gateway() {
  const qc = useQueryClient()
  const agentsQ = useQuery({ queryKey: ['agents'], queryFn: () => get<{ agents: Agent[] }>('/api/v1/agents') })
  const keysQ = useQuery({ queryKey: ['gateway', 'keys'], queryFn: () => get<{ keys: GatewayKey[] }>('/api/v1/gateway/keys'), refetchInterval: 5000 })
  const [keyFilter, setKeyFilter] = useState('')
  const callsQ = useQuery({
    queryKey: ['gateway', 'calls', keyFilter],
    queryFn: () => get<{ calls: GatewayCall[] }>('/api/v1/gateway/calls', { key: keyFilter || undefined, limit: 50 }),
    refetchInterval: 4000,
  })
  const threadsQ = useQuery({
    queryKey: ['gateway', 'threads'],
    queryFn: () => get<{ threads: GatewayThread[] }>('/api/v1/gateway/threads', { limit: 50 }),
    refetchInterval: 6000,
  })
  const agents = agentsQ.data?.agents || []
  const keys = keysQ.data?.keys || []
  const calls = callsQ.data?.calls || []
  const threads = threadsQ.data?.threads || []

  const [showNew, setShowNew] = useState(false)
  const [name, setName] = useState('')
  const [allowed, setAllowed] = useState<string[]>([])
  const [maxBudget, setMaxBudget] = useState('')
  const [maxSpend, setMaxSpend] = useState('')
  const [maxWait, setMaxWait] = useState('')
  const [rateLimit, setRateLimit] = useState('')
  const [err, setErr] = useState('')
  const [created, setCreated] = useState<GatewayKeyCreated | null>(null)
  const [editing, setEditing] = useState<GatewayKey | null>(null)
  const [eAllowed, setEAllowed] = useState<string[]>([])
  const [eBudget, setEBudget] = useState('')
  const [eSpend, setESpend] = useState('')
  const [eWait, setEWait] = useState('')
  const [eRate, setERate] = useState('')
  const [eErr, setEErr] = useState('')

  const invalidate = () => {
    qc.invalidateQueries({ queryKey: ['gateway'] })
    qc.invalidateQueries({ queryKey: ['audit'] })
    qc.invalidateQueries({ queryKey: ['runs'] })
  }

  const create = useMutation({
    mutationFn: () => {
      const rate = rateLimit.trim() ? Number(rateLimit) : null
      return post<GatewayKeyCreated>('/api/v1/gateway/keys', {
        name: name.trim(),
        allowed_agents: allowed,
        max_budget_usd: parseNumber(maxBudget),
        max_spend_usd: parseNumber(maxSpend),
        max_wait_s: parseNumber(maxWait),
        rate_limit_rpm: rate,
      })
    },
    onSuccess: (data) => {
      setCreated(data)
      setShowNew(false)
      setName('')
      setAllowed([])
      setMaxBudget('')
      setMaxSpend('')
      setMaxWait('')
      setRateLimit('')
      setErr('')
      invalidate()
    },
  })
  const edit = useMutation({
    mutationFn: (id: string) =>
      patch(`/api/v1/gateway/keys/${id}`, {
        allowed_agents: eAllowed,
        max_budget_usd: parseNumber(eBudget),
        max_spend_usd: parseNumber(eSpend),
        max_wait_s: parseNumber(eWait),
        rate_limit_rpm: eRate.trim() ? Number(eRate) : null,
      }),
    onSuccess: () => {
      setEditing(null)
      setEErr('')
      invalidate()
    },
  })
  const toggle = useMutation({
    mutationFn: ({ id, enabled }: { id: string; enabled: boolean }) => patch(`/api/v1/gateway/keys/${id}`, { enabled }),
    onSuccess: invalidate,
  })
  const remove = useMutation({
    mutationFn: (id: string) => api(`/api/v1/gateway/keys/${id}`, { method: 'DELETE' }),
    onSuccess: invalidate,
  })
  const removeThread = useMutation({
    mutationFn: (id: string) => api(`/api/v1/gateway/threads/${id}`, { method: 'DELETE' }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['gateway'] })
      qc.invalidateQueries({ queryKey: ['audit'] })
    },
  })

  const toggleAgent = (agentName: string) => {
    setAllowed((current) => (current.includes(agentName) ? current.filter((a) => a !== agentName) : [...current, agentName]))
  }

  const submit = () => {
    const cleanName = name.trim()
    if (cleanName.length < 2 || !/^[a-z0-9][a-z0-9_-]{1,39}$/.test(cleanName)) {
      setErr('Name must be 2–40 characters: lowercase letters, digits, "-" or "_", starting with a letter or digit.')
      return
    }
    const problem = validateLimits(maxBudget, maxSpend, maxWait, rateLimit)
    if (problem) {
      setErr(problem)
      return
    }
    setErr('')
    create.mutate()
  }

  const openEdit = (k: GatewayKey) => {
    setShowNew(false)
    setEditing(k)
    setEAllowed(k.allowed_agents)
    setEBudget(k.max_budget_usd !== null ? String(k.max_budget_usd) : '')
    setESpend(k.max_spend_usd !== null ? String(k.max_spend_usd) : '')
    setEWait(k.max_wait_s !== null ? String(k.max_wait_s) : '')
    setERate(k.rate_limit_rpm !== null ? String(k.rate_limit_rpm) : '')
    setEErr('')
    edit.reset()
  }

  const toggleEditAgent = (agentName: string) => {
    setEAllowed((current) => (current.includes(agentName) ? current.filter((a) => a !== agentName) : [...current, agentName]))
  }

  const submitEdit = () => {
    if (!editing) return
    const problem = validateLimits(eBudget, eSpend, eWait, eRate)
    if (problem) {
      setEErr(problem)
      return
    }
    setEErr('')
    edit.mutate(editing.id)
  }

  const base = window.location.origin
  const sampleAgent = agents[0]?.name || 'scout'
  const snippet = [
    `# Anthropic Messages (Claude SDK / Claude Code)`,
    `POST ${base}/v1/messages`,
    `Authorization: Bearer $GUILDHOUSE_KEY  # or x-api-key`,
    `{"model":"agent:${sampleAgent}","max_tokens":256,`,
    ` "messages":[{"role":"user","content":"Summarise the workspace."}]}`,
    ``,
    `# OpenAI Chat Completions (OpenAI SDK: base_url="${base}/v1")`,
    `POST ${base}/v1/chat/completions`,
  ].join('\n')

  return (
    <div>
      <PageHeader
        eyebrow="Gateway"
        title={
          <>
            Persistent subagents as <span className="display-italic text-accent">a model.</span>
          </>
        }
        lede="Harness-independent agents live in this gateway layer. Any Anthropic-Messages- or OpenAI-Chat-Completions-compatible SDK can call model “agent:<name>”; every request becomes a durable, budgeted, audited run. Issue scoped keys per harness with agent, budget, spend, wait and rate ceilings."
      />

      {created && (
        <section className="gh-card fade-up mb-5 !border-accent/60 bg-accent/[0.045] px-5 py-4">
          <div className="flex items-start justify-between gap-3">
            <div className="min-w-0">
              <div className="eyebrow !text-accent-deep mb-1.5">
                <KeyRound size={12} /> New key — copy it now
              </div>
              <p className="text-[12.5px] leading-relaxed text-ink-soft">
                “{created.name}” is ready. Only its hash is stored — this secret will not be shown again.
              </p>
              <div className="mt-2.5 flex flex-wrap items-center gap-2">
                <code className="break-all rounded-lg border border-ink/20 bg-paper px-3 py-2 font-mono text-[12px] text-ink">{created.key}</code>
                <CopyButton text={created.key} label="Copy key" />
              </div>
            </div>
            <button className="btn btn-ghost btn-sm !px-2" aria-label="Dismiss new key" onClick={() => setCreated(null)}>
              <X size={14} />
            </button>
          </div>
        </section>
      )}

      <section className="gh-card mb-6 px-5 py-4">
        <SectionTitle right={<CopyButton text={snippet} label="Copy endpoints" />}>Quick test · agent-as-model</SectionTitle>
        <div className="grid gap-4 lg:grid-cols-[1fr_1.15fr] lg:items-center">
          <div>
            <p className="text-[13px] leading-relaxed text-muted">
              Point any Messages- or Chat-Completions-compatible SDK or harness at <span className="mono text-ink">{base}</span> and use{' '}
              <span className="mono text-ink">agent:&lt;name&gt;</span> as the model. Caller <span className="mono">system</span> prompts and tool
              definitions are ignored by design: the charter is the system prompt and only its read-only tools exist.
            </p>
            <div className="mt-3 flex flex-wrap gap-1.5 font-mono text-[10.5px] text-ink-soft">
              {['POST /v1/messages', 'POST /v1/chat/completions', 'GET /v1/models', 'GET /v1/gateway/runs/{id}'].map((ep) => (
                <span key={ep} className="rounded border border-line bg-paper px-2 py-0.5">
                  {ep}
                </span>
              ))}
            </div>
            <div className="mt-3 flex items-start gap-2 text-[12px] leading-relaxed text-muted">
              <ShieldCheck size={14} className="mt-0.5 shrink-0 text-accent" />
              <span>
                Keys work only on <span className="mono">/v1/*</span>; the owner token keeps full admin access. Sensitive reads wait for a human
                seal, and every call appears in the ledger below.
              </span>
            </div>
          </div>
          <pre className="scroll-thin overflow-x-auto rounded-lg border border-ink/20 bg-[#17140f] px-3.5 py-3 font-mono text-[10.8px] leading-relaxed text-[#ece4d4]">
            {snippet}
          </pre>
        </div>
      </section>

      <section className="mb-9">
        <SectionTitle
          right={
            <button
              className={`btn btn-sm ${showNew ? '' : 'btn-accent'}`}
              onClick={() => {
                setShowNew((v) => !v)
                setErr('')
                create.reset()
              }}
            >
              {showNew ? <X size={14} /> : <Plus size={14} />} {showNew ? 'Close' : 'New key'}
            </button>
          }
        >
          Scoped gateway keys · {keys.length}
        </SectionTitle>

        {showNew && (
          <section className="gh-card fade-up mb-5 px-5 py-5">
            <div className="grid gap-3 sm:grid-cols-2">
              <div>
                <label className="field-label" htmlFor="gk-name">
                  Key name
                </label>
                <input
                  id="gk-name"
                  className="input mono !text-[12.5px]"
                  placeholder="e.g. release-bot"
                  value={name}
                  onChange={(e) => setName(e.target.value)}
                />
                <p className="mt-1 text-[11.5px] text-muted">Lowercase letters, digits, “-” or “_”. Used as the caller label in runs and audit.</p>
              </div>
              <div>
                <div className="field-label">Allowed agents</div>
                <div className="flex flex-wrap gap-1.5">
                  {agents.map((a) => {
                    const on = allowed.includes(a.name)
                    return (
                      <button
                        key={a.name}
                        type="button"
                        onClick={() => toggleAgent(a.name)}
                        className={`rounded-lg border px-2.5 py-1.5 font-mono text-[11px] transition ${
                          on ? 'border-ink bg-ink text-paper' : 'border-line bg-card text-ink-soft hover:border-ink/40'
                        }`}
                      >
                        {a.name}
                      </button>
                    )
                  })}
                  {!agents.length && <span className="text-[12px] text-muted">No agents yet.</span>}
                </div>
                <p className="mt-1 text-[11.5px] text-muted">{allowed.length ? 'Only these agents can be called (and listed).' : 'None selected → all agents are allowed.'}</p>
              </div>
              <div className="grid grid-cols-2 gap-3 sm:col-span-2 sm:grid-cols-4">
                <div>
                  <label className="field-label" htmlFor="gk-budget">
                    Per-call cap (USD)
                  </label>
                  <input id="gk-budget" className="input mono !text-[12.5px]" placeholder="charter cap" inputMode="decimal" value={maxBudget} onChange={(e) => setMaxBudget(e.target.value)} />
                </div>
                <div>
                  <label className="field-label" htmlFor="gk-spend">
                    Lifetime spend cap (USD)
                  </label>
                  <input id="gk-spend" className="input mono !text-[12.5px]" placeholder="unlimited" inputMode="decimal" value={maxSpend} onChange={(e) => setMaxSpend(e.target.value)} />
                </div>
                <div>
                  <label className="field-label" htmlFor="gk-wait">
                    Max wait (seconds)
                  </label>
                  <input id="gk-wait" className="input mono !text-[12.5px]" placeholder="default (120)" inputMode="decimal" value={maxWait} onChange={(e) => setMaxWait(e.target.value)} />
                </div>
                <div>
                  <label className="field-label" htmlFor="gk-rate">
                    Rate limit (req/min)
                  </label>
                  <input id="gk-rate" className="input mono !text-[12.5px]" placeholder="unlimited" inputMode="numeric" value={rateLimit} onChange={(e) => setRateLimit(e.target.value)} />
                </div>
              </div>
            </div>
            {(err || create.error) && (
              <div className="mt-3">
                <ErrorNote error={err || create.error} />
              </div>
            )}
            <div className="mt-4 flex items-center gap-2">
              <button className="btn btn-accent" onClick={submit} disabled={create.isPending}>
                {create.isPending ? <Spinner size={14} /> : <KeyRound size={14} />} Create key
              </button>
              <button className="btn btn-ghost" onClick={() => setShowNew(false)}>
                Cancel
              </button>
            </div>
          </section>
        )}

        {editing && (
          <section className="gh-card fade-up mb-5 px-5 py-5">
            <div className="mb-4 flex items-start justify-between gap-3">
              <div>
                <div className="eyebrow !text-ink">Edit key · {editing.name}</div>
                <p className="mt-1 text-[12px] leading-relaxed text-muted">
                  Changes apply to the next call. Leave a limit empty to remove it; {editing.key_prefix}… stays unchanged.
                </p>
              </div>
              <button className="btn btn-ghost btn-sm !px-2" aria-label="Close edit" onClick={() => setEditing(null)}>
                <X size={14} />
              </button>
            </div>
            <div className="grid gap-3 sm:grid-cols-2">
              <div>
                <div className="field-label">Allowed agents</div>
                <div className="flex flex-wrap gap-1.5">
                  {agents.map((a) => {
                    const on = eAllowed.includes(a.name)
                    return (
                      <button
                        key={a.name}
                        type="button"
                        onClick={() => toggleEditAgent(a.name)}
                        className={`rounded-lg border px-2.5 py-1.5 font-mono text-[11px] transition ${
                          on ? 'border-ink bg-ink text-paper' : 'border-line bg-card text-ink-soft hover:border-ink/40'
                        }`}
                      >
                        {a.name}
                      </button>
                    )
                  })}
                </div>
                <p className="mt-1 text-[11.5px] text-muted">{eAllowed.length ? 'Only these agents can be called (and listed).' : 'None selected → all agents are allowed.'}</p>
              </div>
              <div className="grid grid-cols-2 gap-3">
                <div>
                  <label className="field-label" htmlFor="ge-budget">
                    Per-call cap (USD)
                  </label>
                  <input id="ge-budget" className="input mono !text-[12.5px]" placeholder="charter cap" inputMode="decimal" value={eBudget} onChange={(e) => setEBudget(e.target.value)} />
                </div>
                <div>
                  <label className="field-label" htmlFor="ge-spend">
                    Lifetime spend cap (USD)
                  </label>
                  <input id="ge-spend" className="input mono !text-[12.5px]" placeholder="unlimited" inputMode="decimal" value={eSpend} onChange={(e) => setESpend(e.target.value)} />
                </div>
                <div>
                  <label className="field-label" htmlFor="ge-wait">
                    Max wait (seconds)
                  </label>
                  <input id="ge-wait" className="input mono !text-[12.5px]" placeholder="default (120)" inputMode="decimal" value={eWait} onChange={(e) => setEWait(e.target.value)} />
                </div>
                <div>
                  <label className="field-label" htmlFor="ge-rate">
                    Rate limit (req/min)
                  </label>
                  <input id="ge-rate" className="input mono !text-[12.5px]" placeholder="unlimited" inputMode="numeric" value={eRate} onChange={(e) => setERate(e.target.value)} />
                </div>
              </div>
            </div>
            {(eErr || edit.error) && (
              <div className="mt-3">
                <ErrorNote error={eErr || edit.error} />
              </div>
            )}
            <div className="mt-4 flex items-center gap-2">
              <button className="btn btn-accent" onClick={submitEdit} disabled={edit.isPending}>
                {edit.isPending ? <Spinner size={14} /> : <KeyRound size={14} />} Save changes
              </button>
              <button className="btn btn-ghost" onClick={() => setEditing(null)}>
                Cancel
              </button>
            </div>
          </section>
        )}

        {keysQ.isLoading ? (
          <div className="flex items-center gap-2 py-8 text-muted">
            <Spinner /> Loading gateway keys…
          </div>
        ) : keysQ.error ? (
          <ErrorNote error={keysQ.error} />
        ) : keys.length === 0 ? (
          <EmptyState
            icon={<KeyRound size={26} />}
            title="No gateway keys yet"
            body="Create a scoped key to let a harness call chosen agents with budget, spend and rate ceilings — or use the owner token directly."
            action={
              <button className="btn btn-accent" onClick={() => setShowNew(true)}>
                <Plus size={14} /> New key
              </button>
            }
          />
        ) : (
          <div className="grid gap-4 lg:grid-cols-2">
            {keys.map((k) => (
              <article key={k.id} className={`gh-card px-5 py-4 ${k.enabled ? '' : 'opacity-80'}`}>
                <div className="flex items-start justify-between gap-3">
                  <div className="min-w-0">
                    <div className="flex flex-wrap items-center gap-2">
                      <StatusStamp status={k.enabled ? 'active' : 'paused'} label={k.enabled ? 'Enabled' : 'Paused'} />
                      <span className="font-mono text-[10px] text-faint">{k.id}</span>
                    </div>
                    <h3 className="mt-2 font-display text-[21px] leading-tight text-ink">{k.name}</h3>
                    <div className="mt-1.5 flex flex-wrap items-center gap-x-3 gap-y-1 font-mono text-[10.5px] text-muted">
                      <span className="rounded border border-line bg-paper px-1.5 py-0.5 text-ink-soft">{k.key_prefix}…</span>
                      <span>created {timeAgo(k.created_at)}</span>
                      <span>last used {k.last_used_at ? timeAgo(k.last_used_at) : 'never'}</span>
                    </div>
                  </div>
                  <div className="flex shrink-0 items-center gap-1">
                    <button className="btn btn-ghost btn-sm" onClick={() => openEdit(k)}>
                      Edit
                    </button>
                    <button className="btn btn-sm" disabled={toggle.isPending} onClick={() => toggle.mutate({ id: k.id, enabled: !k.enabled })}>
                      {k.enabled ? 'Pause' : 'Resume'}
                    </button>
                    <button
                      className="btn btn-ghost btn-sm !px-2 text-accent-deep"
                      title="Delete key"
                      disabled={remove.isPending}
                      onClick={() => {
                        if (window.confirm(`Delete gateway key "${k.name}"? Calls already made stay in the call log.`)) remove.mutate(k.id)
                      }}
                    >
                      <Trash2 size={13} />
                    </button>
                  </div>
                </div>
                <KeyLimits k={k} />
              </article>
            ))}
          </div>
        )}
      </section>

      <section>
        <SectionTitle
          right={
            <div className="flex items-center gap-2">
              <select className="select !w-auto !py-1.5 !text-[12px]" aria-label="Filter calls by key" value={keyFilter} onChange={(e) => setKeyFilter(e.target.value)}>
                <option value="">All callers</option>
                {keys.map((k) => (
                  <option key={k.id} value={k.name}>
                    key: {k.name}
                  </option>
                ))}
              </select>
            </div>
          }
        >
          Recent gateway calls · {calls.length}
        </SectionTitle>
        {callsQ.isLoading ? (
          <div className="flex items-center gap-2 py-8 text-muted">
            <Spinner /> Loading calls…
          </div>
        ) : callsQ.error ? (
          <ErrorNote error={callsQ.error} />
        ) : calls.length === 0 ? (
          <EmptyState
            icon={<Route size={26} />}
            title="No gateway calls yet"
            body="Calls made through POST /v1/messages or POST /v1/chat/completions appear here with their key, agent, run status and tree cost."
          />
        ) : (
          <div className="gh-card overflow-hidden">
            {calls.map((c) => (
              <div
                key={c.id}
                className="grid gap-2 border-b border-line/70 px-4 py-3 last:border-b-0 sm:grid-cols-[8.5rem_minmax(0,1fr)_auto] sm:items-center"
              >
                <div className="font-mono text-[10.5px] text-muted">
                  <div className="text-ink-soft">{timeAgo(c.created_at)}</div>
                  <div className="text-faint">{fmtTime(c.created_at)}</div>
                </div>
                <div className="min-w-0">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="rounded-full border border-line bg-paper px-2 py-0.5 font-mono text-[10px] text-ink">
                      {c.key_name ? `key: ${c.key_name}` : 'owner token'}
                    </span>
                    <span className="text-[12px] text-muted">
                      caller <b className="font-medium text-ink-soft">{c.caller}</b>
                    </span>
                    <span className="text-[12px] text-faint">→</span>
                    <Link to={`/agents/${c.agent}`} className="flex items-center gap-1.5 font-mono text-[12px] font-medium text-ink hover:text-accent">
                      <Avatar name={c.agent} size={18} /> {c.agent}
                    </Link>
                  </div>
                  <div className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-1 text-[11px] text-muted">
                    <Link to={`/runs/${c.run_id}`} className="mono text-[11px] text-accent-deep hover:underline">
                      {shortId(c.run_id)} →
                    </Link>
                    {c.thread_key && (
                      <span>
                        thread <span className="mono text-ink-soft">{c.thread_key}</span>
                      </span>
                    )}
                    {c.termination_reason && c.run_status !== 'completed' && <span>{c.termination_reason}</span>}
                  </div>
                </div>
                <div className="flex items-center justify-between gap-3 sm:justify-end">
                  {c.run_status ? <StatusStamp status={c.run_status} /> : <span className="font-mono text-[10px] text-faint">no run</span>}
                  <span className="w-16 text-right font-mono text-[11.5px] text-ink">{fmtCost(c.cost_usd)}</span>
                </div>
              </div>
            ))}
          </div>
        )}
      </section>

      <section className="mt-9">
        <SectionTitle>Thread memory · {threads.length}</SectionTitle>
        {threadsQ.isLoading ? (
          <div className="flex items-center gap-2 py-8 text-muted">
            <Spinner /> Loading thread memory…
          </div>
        ) : threadsQ.error ? (
          <ErrorNote error={threadsQ.error} />
        ) : threads.length === 0 ? (
          <EmptyState
            icon={<Route size={26} />}
            title="No thread memory yet"
            body="Calls with metadata.thread_id keep a bounded transcript per (agent, thread key). Memory is listed here — and can be forgotten at any time."
          />
        ) : (
          <div className="gh-card overflow-hidden">
            {threads.map((t) => (
              <div key={t.id} className="flex flex-wrap items-center gap-3 border-b border-line/70 px-4 py-3 last:border-b-0">
                <Avatar name={t.agent} size={22} />
                <div className="min-w-0 flex-1">
                  <div className="flex flex-wrap items-center gap-2">
                    <Link to={`/agents/${t.agent}`} className="mono text-[12px] font-medium text-ink hover:text-accent">
                      {t.agent}
                    </Link>
                    <span className="break-all font-mono text-[11.5px] text-ink-soft">{t.thread_key}</span>
                  </div>
                  <div className="mt-0.5 flex flex-wrap items-center gap-x-3 gap-y-0.5 font-mono text-[10.5px] text-muted">
                    <span>{t.turn_count} exchanges</span>
                    <span>{t.chars} chars stored (max 6000)</span>
                    {t.pending > 0 && <span className="text-accent-deep">{t.pending} pending</span>}
                    <span>updated {timeAgo(t.updated_at)}</span>
                  </div>
                </div>
                <button
                  className="btn btn-ghost btn-sm !px-2 text-accent-deep"
                  title="Forget thread memory"
                  disabled={removeThread.isPending}
                  onClick={() => {
                    if (window.confirm(`Forget thread memory for "${t.thread_key}" on ${t.agent}? The next call with this thread id starts fresh.`)) removeThread.mutate(t.id)
                  }}
                >
                  <Trash2 size={13} />
                </button>
              </div>
            ))}
          </div>
        )}
      </section>
    </div>
  )
}
