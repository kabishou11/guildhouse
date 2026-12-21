import { useQuery } from '@tanstack/react-query'
import { CheckCircle2, Inbox, ShieldCheck } from 'lucide-react'
import { get } from '../api'
import type { Approval } from '../types'
import ApprovalCard from '../components/ApprovalCard'
import { EmptyState, ErrorNote, PageHeader, Spinner } from '../components/ui'

export default function Approvals() {
  const pending = useQuery({
    queryKey: ['approvals', 'pending'],
    queryFn: () => get<{ approvals: Approval[] }>('/api/v1/approvals', { status: 'pending' }),
    refetchInterval: 3500,
  })
  const all = useQuery({
    queryKey: ['approvals', 'all'],
    queryFn: () => get<{ approvals: Approval[] }>('/api/v1/approvals', { status: 'all', limit: 100 }),
    refetchInterval: 5000,
  })
  const pendingRows = pending.data?.approvals || []
  const history = (all.data?.approvals || []).filter((a) => a.status !== 'pending')

  return (
    <div>
      <PageHeader
        eyebrow="Approvals"
        title={
          <>
            Decisions that carry <span className="display-italic text-accent">your seal.</span>
          </>
        }
        lede="When an agent asks to read a sensitive file, its run suspends at a checkpoint and waits here. Nothing sensitive is read, no turn is burned, and a decision resumes the exact same run."
      />

      <div className="mb-6 grid gap-3 sm:grid-cols-3">
        {[
          { icon: Inbox, title: 'Durable suspension', body: 'The run ends its coroutine and waits as data — a restart changes nothing.' },
          { icon: ShieldCheck, title: 'Single-use capability', body: 'One approval authorises one tool call, once. A cancelled run cannot be revived by an old seal.' },
          { icon: CheckCircle2, title: 'On the record', body: 'Decisions are appended to the hash-chained audit log with your optional note.' },
        ].map(({ icon: Icon, title, body }) => (
          <div key={title} className="gh-card-flat flex items-start gap-3 px-4 py-3.5">
            <Icon size={16} className="mt-0.5 shrink-0 text-accent" />
            <div>
              <div className="text-[13px] font-semibold text-ink">{title}</div>
              <div className="mt-0.5 text-[12px] leading-relaxed text-muted">{body}</div>
            </div>
          </div>
        ))}
      </div>

      <section className="mb-8">
        <div className="mb-3 flex items-center justify-between">
          <h2 className="eyebrow flex items-center gap-2 !text-ink">
            Waiting for your seal
            {pendingRows.length > 0 && <span className="rounded-full bg-accent px-1.5 py-0.5 font-mono text-[10px] normal-case tracking-normal text-white">{pendingRows.length}</span>}
          </h2>
          {pending.isFetching && <Spinner size={13} className="text-muted" />}
        </div>
        {pending.isLoading ? (
          <div className="flex items-center gap-2 py-8 text-muted"><Spinner /> Opening the inbox…</div>
        ) : pending.error ? (
          <ErrorNote error={pending.error} />
        ) : pendingRows.length === 0 ? (
          <EmptyState
            icon={<Inbox size={26} />}
            title="The desk is clear"
            body="Nothing is waiting for a human decision. When an agent reaches a sensitive path, the request appears here and in the run's timeline."
          />
        ) : (
          <div className="grid gap-4 xl:grid-cols-2">
            {pendingRows.map((a) => (
              <ApprovalCard key={a.id} approval={a} />
            ))}
          </div>
        )}
      </section>

      <section>
        <h2 className="eyebrow mb-3 !text-ink">Decided history</h2>
        {all.isLoading ? (
          <div className="flex items-center gap-2 py-6 text-muted"><Spinner /> Loading history…</div>
        ) : history.length === 0 ? (
          <div className="rounded-xl border border-dashed border-line-strong px-4 py-6 text-center text-[12.5px] text-muted">No decisions recorded yet.</div>
        ) : (
          <div className="space-y-2">
            {history.map((a) => (
              <ApprovalCard key={a.id} approval={a} compact />
            ))}
          </div>
        )}
      </section>
    </div>
  )
}
