import { useEffect, useRef, useState } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import { ArrowUpRight, FileText, MessageSquare, Search as SearchIcon, ScrollText, X } from 'lucide-react'
import { get } from '../api'
import type { Agent, SearchHit } from '../types'
import { EmptyState, ErrorNote, PageHeader, Snippet, Spinner } from '../components/ui'

const KIND_ICON: Record<string, typeof FileText> = {
  report: ScrollText,
  message: MessageSquare,
  artifact: FileText,
}

function hitLink(h: SearchHit): { to: string; label: string } {
  if (h.kind === 'report') return { to: `/runs/${h.ref_id}`, label: 'Open run' }
  if (h.agent_name) return { to: `/agents/${h.agent_name}`, label: `Open ${h.agent_name}` }
  return { to: '/runs', label: 'Open runs' }
}

export default function Search() {
  const [params, setParams] = useSearchParams()
  const initialQ = params.get('q') || ''
  const [input, setInput] = useState(initialQ)
  const [kind, setKind] = useState(params.get('kind') || '')
  const [agentId, setAgentId] = useState(params.get('agent') || '')
  const [q, setQ] = useState(initialQ.trim())
  const inputRef = useRef<HTMLInputElement | null>(null)

  // debounce typing into the committed query and the URL
  useEffect(() => {
    const t = window.setTimeout(() => {
      const next = input.trim()
      setQ(next)
      const p = new URLSearchParams()
      if (next) p.set('q', next)
      if (kind) p.set('kind', kind)
      if (agentId) p.set('agent', agentId)
      setParams(p, { replace: true })
    }, 220)
    return () => window.clearTimeout(t)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [input, kind, agentId])

  const agents = useQuery({ queryKey: ['agents'], queryFn: () => get<{ agents: Agent[] }>('/api/v1/agents') })
  const search = useQuery({
    queryKey: ['search', q, kind, agentId],
    queryFn: () => get<{ query: string; results: SearchHit[] }>('/api/v1/search', { q, kind: kind || undefined, agent_id: agentId || undefined, limit: 40 }),
    enabled: q.length > 0,
  })
  const hits = search.data?.results || []

  return (
    <div>
      <PageHeader
        eyebrow="Search"
        title={
          <>
            Ask the <span className="display-italic text-accent">archive.</span>
          </>
        }
        lede="Full-text search across every message, final report and published artifact. Backed by SQLite FTS5 with a trigram index: English works, 中文 works, and 2-character CJK queries fall back to LIKE."
      />

      <div className="gh-card px-4 py-4 sm:px-5">
        <div className="flex items-center gap-3 rounded-xl border border-ink bg-card px-3.5 py-2.5 transition focus-within:shadow-[0_0_0_3px_rgba(213,71,42,0.18)]">
          <SearchIcon size={18} className="shrink-0 text-muted" />
          <input
            ref={inputRef}
            className="min-w-0 flex-1 border-0 bg-transparent text-[15px] text-ink outline-none placeholder:text-faint"
            placeholder="Search findings, messages, artifacts…  e.g. 'retry queue' or '并发安全'"
            value={input}
            autoFocus
            onChange={(e) => setInput(e.target.value)}
            aria-label="Search query"
          />
          {input && (
            <button className="btn btn-ghost btn-sm !px-2" onClick={() => { setInput(''); inputRef.current?.focus() }} aria-label="Clear search">
              <X size={15} />
            </button>
          )}
        </div>
        <div className="mt-3 flex flex-wrap items-center gap-2.5">
          <div className="flex items-center gap-2">
            <label htmlFor="search-kind" className="field-label !mb-0">Kind</label>
            <select id="search-kind" className="select !w-[140px] !py-1.5 !text-[12.5px]" value={kind} onChange={(e) => setKind(e.target.value)}>
              <option value="">Any kind</option>
              <option value="report">Reports</option>
              <option value="message">Messages</option>
              <option value="artifact">Artifacts</option>
            </select>
          </div>
          <div className="flex items-center gap-2">
            <label htmlFor="search-agent" className="field-label !mb-0">Agent</label>
            <select id="search-agent" className="select !w-[150px] !py-1.5 !text-[12.5px]" value={agentId} onChange={(e) => setAgentId(e.target.value)}>
              <option value="">Any agent</option>
              {(agents.data?.agents || []).map((a) => (
                <option key={a.id} value={a.id}>
                  {a.name}
                </option>
              ))}
            </select>
          </div>
          <div className="ml-auto font-mono text-[10.5px] text-muted">
            {q ? (search.isFetching ? 'searching…' : `${hits.length} hit${hits.length === 1 ? '' : 's'}`) : 'type to search'}
          </div>
        </div>
      </div>

      <div className="mt-5">
        {!q ? (
          <EmptyState
            icon={<SearchIcon size={26} />}
            title="Search the office archive"
            body={
              <>
                Try <button className="gh-link" onClick={() => setInput('retry')}>retry</button>,{' '}
                <button className="gh-link" onClick={() => setInput('unbounded')}>unbounded</button> or{' '}
                <button className="gh-link" onClick={() => setInput('并发安全')}>并发安全</button>. Results include the agent, a snippet and a jump link.
              </>
            }
          />
        ) : search.isLoading ? (
          <div className="flex items-center gap-2 py-10 text-muted"><Spinner /> Searching messages, reports and artifacts…</div>
        ) : search.error ? (
          <ErrorNote error={search.error} />
        ) : hits.length === 0 ? (
          <EmptyState
            icon={<SearchIcon size={26} />}
            title="No matches"
            body="Nothing in the archive matches that query and filter. Try fewer words, a different kind, or clear the agent filter."
          />
        ) : (
          <div className="space-y-3">
            {hits.map((h, i) => {
              const Icon = KIND_ICON[h.kind] || FileText
              const link = hitLink(h)
              return (
                <article key={`${h.kind}-${h.ref_id}-${i}`} className="gh-card-soft px-4.5 py-4" style={{ padding: '16px 18px' }}>
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="tag !border-ink !text-ink">
                      <Icon size={11} /> {h.kind}
                    </span>
                    {h.agent_name && (
                      <Link to={`/agents/${h.agent_name}`} className="mono text-[11.5px] font-medium text-ink hover:text-accent">
                        {h.agent_name}
                      </Link>
                    )}
                    <span className="truncate font-mono text-[10.5px] text-faint">{h.ref_id}</span>
                    <Link to={link.to} className="gh-link ml-auto inline-flex items-center gap-1 text-[12px]">
                      {link.label} <ArrowUpRight size={12} />
                    </Link>
                  </div>
                  {h.title && <div className="mt-2 font-display text-[18px] leading-snug text-ink">{h.title}</div>}
                  <div className="mt-1.5 text-[13px] leading-relaxed text-ink-soft">
                    <Snippet text={h.snippet} />
                  </div>
                </article>
              )
            })}
          </div>
        )}
      </div>
    </div>
  )
}
