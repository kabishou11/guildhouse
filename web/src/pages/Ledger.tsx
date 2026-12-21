import { useMemo, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { BookOpen, CheckCircle2, Coins, Download, RefreshCw, ShieldAlert, ShieldCheck } from 'lucide-react'
import { downloadWithAuth, get } from '../api'
import type { AuditEntry, ChainInfo, UsageSummary } from '../types'
import {
  CostBar,
  ErrorNote,
  PageHeader,
  SectionTitle,
  Spinner,
  fmtCost,
  fmtTime,
  fmtTokens,
  timeAgo,
} from '../components/ui'

function DailyBars({ rows }: { rows: UsageSummary['rows'] }) {
  const shown = rows.slice(-12)
  const max = Math.max(0.000001, ...shown.map((r) => r.cost_usd))
  if (!shown.length) {
    return <div className="flex h-[140px] items-center justify-center text-[12.5px] text-muted">No usage recorded yet.</div>
  }
  return (
    <div>
      <div className="flex h-[140px] items-end gap-2 border-b border-ink/25 pb-0">
        {shown.map((r) => (
          <div key={String(r.key)} className="group flex h-full min-w-0 flex-1 flex-col items-center justify-end gap-1.5" title={`${r.key} · ${fmtCost(r.cost_usd, 4)} · ${r.calls} calls`}>
            <span className="font-mono text-[9.5px] text-muted opacity-0 transition group-hover:opacity-100">{fmtCost(r.cost_usd, 4)}</span>
            <div
              className="w-full max-w-[34px] rounded-t-[4px] border border-b-0 border-ink bg-ink/85 transition group-hover:bg-accent"
              style={{ height: `${Math.max(4, (r.cost_usd / max) * 100)}%` }}
            />
          </div>
        ))}
      </div>
      <div className="mt-1.5 flex gap-2">
        {shown.map((r) => (
          <div key={String(r.key)} className="min-w-0 flex-1 truncate text-center font-mono text-[9px] text-faint">
            {String(r.key).slice(5)}
          </div>
        ))}
      </div>
    </div>
  )
}

function actionTone(action: string): string {
  if (action.includes('denied') || action.includes('exceeded') || action.includes('cancelled') || action.includes('failed')) return 'text-accent-deep'
  if (action.includes('finished') || action.includes('created') || action.includes('started')) return 'text-ink'
  if (action.includes('approval')) return 'text-amber'
  return 'text-ink-soft'
}

export default function Ledger() {
  const [verifying, setVerifying] = useState(false)
  const [verifyResult, setVerifyResult] = useState<ChainInfo | null>(null)
  const usage = useQuery({ queryKey: ['usage', 'agent'], queryFn: () => get<UsageSummary>('/api/v1/usage', { group_by: 'agent' }), refetchInterval: 5000 })
  const daily = useQuery({ queryKey: ['usage', 'day'], queryFn: () => get<UsageSummary>('/api/v1/usage', { group_by: 'day' }), refetchInterval: 5000 })
  const audit = useQuery({ queryKey: ['audit', 'ledger'], queryFn: () => get<{ entries: AuditEntry[]; chain: ChainInfo }>('/api/v1/audit', { limit: 150 }), refetchInterval: 5000 })

  const chain = verifyResult || audit.data?.chain
  const totals = usage.data?.totals
  const agentRows = usage.data?.rows || []
  const maxAgentCost = Math.max(0.000001, ...agentRows.map((r) => r.cost_usd))
  const entries = useMemo(() => [...(audit.data?.entries || [])].sort((a, b) => b.seq - a.seq), [audit.data?.entries])

  const verifyNow = async () => {
    setVerifying(true)
    try {
      const res = await get<ChainInfo>('/api/v1/audit/verify')
      setVerifyResult(res)
      audit.refetch()
    } catch (err) {
      setVerifyResult({ ok: false, checked: 0, error: err instanceof Error ? err.message : 'Verify failed' })
    } finally {
      setVerifying(false)
    }
  }

  return (
    <div>
      <PageHeader
        eyebrow="Ledger"
        title={
          <>
            Every token and every decision <span className="display-italic text-accent">leaves a receipt.</span>
          </>
        }
        lede="Usage comes from the engine's own model-call ledger, not a provider dashboard. The audit log is append-only in SQLite and hash-chained from genesis, so any edit breaks verification."
        actions={
          <>
            <button className="btn" onClick={verifyNow} disabled={verifying}>
              {verifying ? <Spinner size={13} /> : <ShieldCheck size={14} />} Verify chain
            </button>
            <button className="btn btn-ink" onClick={() => downloadWithAuth('/api/v1/audit/export', 'guildhouse-audit.ndjson')}>
              <Download size={14} /> Export NDJSON
            </button>
          </>
        }
      />

      <div className="mb-5 grid gap-3.5 sm:grid-cols-2 xl:grid-cols-4">
        <div className="gh-card-soft px-5 py-4">
          <div className="eyebrow flex items-center gap-1.5"><Coins size={11} /> Total spend</div>
          <div className="mt-2.5 font-display text-[32px] leading-none text-ink">{fmtCost(totals?.cost_usd || 0)}</div>
          <div className="mt-2 text-[12px] text-muted">settled from {totals?.calls || 0} model calls</div>
        </div>
        <div className="gh-card-soft px-5 py-4">
          <div className="eyebrow flex items-center gap-1.5"><BookOpen size={11} /> Tokens</div>
          <div className="mt-2.5 font-display text-[32px] leading-none text-ink">{fmtTokens((totals?.prompt_tokens || 0) + (totals?.completion_tokens || 0))}</div>
          <div className="mt-2 font-mono text-[11px] text-muted">{fmtTokens(totals?.prompt_tokens)} in · {fmtTokens(totals?.completion_tokens)} out</div>
        </div>
        <div className="gh-card-soft px-5 py-4">
          <div className="eyebrow flex items-center gap-1.5"><ShieldCheck size={11} /> Audit chain</div>
          <div className="mt-2.5 flex items-center gap-2">
            {chain ? (
              <span className="stamp stamp-lg" style={{ color: chain.ok ? '#2b6a4b' : '#b1351b', borderColor: chain.ok ? '#2b6a4b' : '#b1351b' }}>
                {chain.ok ? <CheckCircle2 size={13} /> : <ShieldAlert size={13} />} {chain.ok ? 'verified' : 'broken'}
              </span>
            ) : (
              <Spinner size={16} />
            )}
          </div>
          <div className="mt-2.5 font-mono text-[11px] text-muted">
            {chain ? `${chain.checked} entries${chain.head_hash ? ` · head ${chain.head_hash.slice(0, 12)}…` : ''}` : 'checking…'}
          </div>
        </div>
        <div className="gh-card-soft px-5 py-4">
          <div className="eyebrow flex items-center gap-1.5"><ShieldAlert size={11} /> Append-only guard</div>
          <div className="mt-2.5 font-display text-[26px] leading-none text-ink">2 triggers</div>
          <div className="mt-2 text-[12px] text-muted">UPDATE and DELETE on audit_log are rejected at the database layer.</div>
        </div>
      </div>

      {chain && !chain.ok && (
        <div className="mb-5 rounded-xl border border-accent/50 bg-accent/8 px-4 py-3 text-[13px] text-accent-deep">
          Chain verification failed: {chain.error || 'hash mismatch'} (seq {chain.broken_seq ?? '?'}). Do not trust this ledger until investigated.
        </div>
      )}
      {(verifyResult && (
        <div className="mb-5 font-mono text-[11px] text-muted">
          Last manual verification: <span className={verifyResult.ok ? 'text-green' : 'text-accent-deep'}>{verifyResult.ok ? 'valid' : 'BROKEN'}</span> · {verifyResult.checked} entries recomputed from genesis.
        </div>
      )) || null}

      <div className="mb-5 grid gap-5 xl:grid-cols-[1.05fr_0.95fr]">
        <section className="gh-card px-5 py-5">
          <SectionTitle right={<span className="font-mono text-[10.5px] text-faint">by agent</span>}>Usage &amp; cost</SectionTitle>
          {usage.isLoading ? (
            <div className="flex items-center gap-2 py-8 text-muted"><Spinner /> Summing the ledger…</div>
          ) : usage.error ? (
            <ErrorNote error={usage.error} />
          ) : agentRows.length === 0 ? (
            <div className="py-8 text-center text-[12.5px] text-muted">No model calls yet.</div>
          ) : (
            <div className="space-y-3.5">
              {agentRows.map((r) => (
                <div key={String(r.key)}>
                  <div className="flex items-baseline justify-between gap-2">
                    <div className="min-w-0">
                      <span className="mono text-[12.5px] font-semibold text-ink">{r.key}</span>
                      <span className="ml-2 text-[12px] text-muted">{r.label}</span>
                    </div>
                    <div className="shrink-0 font-mono text-[11.5px] text-ink">
                      {fmtCost(r.cost_usd, 4)} <span className="text-muted">· {r.calls} calls · {fmtTokens(r.prompt_tokens + r.completion_tokens)} tok</span>
                    </div>
                  </div>
                  <div className="mt-1.5 h-[7px] overflow-hidden rounded-full border border-ink/40 bg-paper-deep">
                    <div className="h-full bg-ink/80" style={{ width: `${Math.max(2, (r.cost_usd / maxAgentCost) * 100)}%` }} />
                  </div>
                </div>
              ))}
              <div className="mt-2 border-t border-line pt-3 font-mono text-[10.5px] text-muted">
                {totals?.cache_read_tokens ? `${fmtTokens(totals.cache_read_tokens)} cache-read tokens · ` : ''}costs priced from guildhouse.toml; unpriced models are never called.
              </div>
            </div>
          )}
        </section>

        <section className="gh-card px-5 py-5">
          <SectionTitle right={<span className="font-mono text-[10.5px] text-faint">daily spend · USD</span>}>Burn over time</SectionTitle>
          {daily.isLoading ? (
            <div className="flex items-center gap-2 py-8 text-muted"><Spinner /> Loading days…</div>
          ) : (
            <>
              <DailyBars rows={daily.data?.rows || []} />
              <p className="mt-3 text-[12px] leading-relaxed text-muted">
                Every task tree carries a hard USD cap. A call is admitted only if its worst-case reservation fits under the cap; children draw from the same pot.
              </p>
            </>
          )}
        </section>
      </div>

      <section className="gh-card px-5 py-5">
        <SectionTitle
          right={
            chain ? (
              <span className="stamp stamp-straight" style={{ color: chain.ok ? '#2b6a4b' : '#b1351b', borderColor: chain.ok ? '#2b6a4b' : '#b1351b' }}>
                {chain.ok ? 'chain valid' : 'chain broken'}
              </span>
            ) : null
          }
        >
          Audit log · newest first
        </SectionTitle>
        {audit.isLoading ? (
          <div className="flex items-center gap-2 py-8 text-muted"><Spinner /> Loading receipts…</div>
        ) : audit.error ? (
          <ErrorNote error={audit.error} />
        ) : entries.length === 0 ? (
          <div className="py-8 text-center text-[12.5px] text-muted">No audit entries yet.</div>
        ) : (
          <div className="scroll-thin max-h-[62vh] overflow-y-auto">
            <div className="hidden grid-cols-[54px_80px_110px_150px_1fr_130px] gap-2 border-b border-ink/15 px-2 pb-2 md:grid">
              {['seq', 'when', 'actor', 'action', 'subject', 'hash'].map((h) => (
                <span key={h} className="eyebrow !text-[9.5px]">{h}</span>
              ))}
            </div>
            {entries.map((e) => (
              <details key={e.seq} className="group border-b border-line/70 last:border-0">
                <summary className="grid cursor-pointer list-none grid-cols-2 gap-x-3 gap-y-1 px-2 py-2.5 transition hover:bg-paper-deep/35 md:grid-cols-[54px_80px_110px_150px_1fr_130px] md:items-center">
                  <span className="font-mono text-[11px] text-faint">#{e.seq}</span>
                  <span className="font-mono text-[11px] text-muted" title={fmtTime(e.ts)}>{timeAgo(e.ts)}</span>
                  <span className="truncate font-mono text-[11px] text-ink-soft">{e.actor}</span>
                  <span className={`mono text-[11.5px] font-semibold ${actionTone(e.action)}`}>{e.action}</span>
                  <span className="truncate font-mono text-[11px] text-muted">
                    {e.subject_type}:{e.subject_id}
                  </span>
                  <span className="truncate font-mono text-[10.5px] text-faint" title={e.hash}>{e.hash.slice(0, 14)}…</span>
                </summary>
                <div className="px-2 pb-3">
                  <div className="grid gap-2 rounded-lg border border-line bg-paper-deep/40 px-3 py-2.5 font-mono text-[10.5px] text-muted md:grid-cols-2">
                    <div><span className="text-faint">prev </span>{e.prev_hash}</div>
                    <div><span className="text-faint">hash </span>{e.hash}</div>
                    <div className="md:col-span-2"><span className="text-faint">ts </span>{e.ts}{e.session_id ? ` · session ${e.session_id}` : ''}</div>
                  </div>
                  <pre className="scroll-thin mt-2 max-h-48 overflow-auto rounded-lg bg-ink px-3 py-2.5 font-mono text-[11px] leading-relaxed text-paper">{JSON.stringify(e.data, null, 2)}</pre>
                </div>
              </details>
            ))}
          </div>
        )}
      </section>
    </div>
  )
}
