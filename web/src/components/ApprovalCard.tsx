import { useState } from 'react'
import { Link } from 'react-router-dom'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { Check, FileKey2, Hand, ShieldX, X } from 'lucide-react'
import { post } from '../api'
import type { Approval } from '../types'
import { Avatar, ErrorNote, StatusStamp, fmtTime, shortId, timeAgo } from './ui'

export default function ApprovalCard({ approval, compact = false }: { approval: Approval; compact?: boolean }) {
  const qc = useQueryClient()
  const [reason, setReason] = useState('')
  const pending = approval.status === 'pending'
  const mutation = useMutation({
    mutationFn: (decision: 'approve' | 'deny') =>
      post<{ run_id: string }>(`/api/v1/approvals/${approval.id}/decision`, { decision, reason: reason.trim() }),
    onSuccess: () => {
      setReason('')
      qc.invalidateQueries({ queryKey: ['approvals'] })
      qc.invalidateQueries({ queryKey: ['overview'] })
      qc.invalidateQueries({ queryKey: ['run', approval.run_id] })
      qc.invalidateQueries({ queryKey: ['runs'] })
      qc.invalidateQueries({ queryKey: ['agent'] })
      qc.invalidateQueries({ queryKey: ['org'] })
      qc.invalidateQueries({ queryKey: ['audit'] })
    },
  })

  if (!pending || compact) {
    return (
      <div className="gh-card-flat flex flex-wrap items-center gap-x-3 gap-y-1.5 px-3.5 py-2.5">
        <StatusStamp status={approval.status} />
        <span className="text-[13px] font-medium text-ink">{approval.request.summary || approval.tool_name}</span>
        {approval.agent_name && <span className="text-[12px] text-muted">by {approval.agent_name}</span>}
        {approval.decision_reason && <span className="text-[12px] text-ink-soft">“{approval.decision_reason}”</span>}
        <span className="ml-auto font-mono text-[10.5px] text-faint" title={fmtTime(approval.decided_at || approval.created_at)}>
          {timeAgo(approval.decided_at || approval.created_at)}
        </span>
      </div>
    )
  }

  return (
    <div className="gh-card overflow-hidden">
      <div className="flex items-center justify-between gap-3 border-b border-line bg-accent/6 px-4 py-2.5">
        <div className="flex items-center gap-2.5">
          <Hand size={15} className="text-accent" />
          <span className="eyebrow !text-accent-deep">Needs your seal</span>
        </div>
        <span className="font-mono text-[10.5px] text-muted" title={fmtTime(approval.created_at)}>
          {timeAgo(approval.created_at)}
        </span>
      </div>
      <div className="px-4 py-4">
        <div className="flex items-start gap-3">
          {approval.agent_name ? <Avatar name={approval.agent_name} size={38} title={approval.agent_title} /> : <FileKey2 size={22} className="mt-1 text-muted" />}
          <div className="min-w-0 flex-1">
            <div className="text-[14px] font-medium leading-snug text-ink">{approval.request.summary || `${approval.tool_name} request`}</div>
            <div className="mt-1 flex flex-wrap items-center gap-x-2 gap-y-1 font-mono text-[11px] text-muted">
              <span>{approval.agent_name || 'agent'}</span>
              <span>·</span>
              <Link to={`/runs/${approval.run_id}`} className="gh-link">
                run {shortId(approval.run_id)}
              </Link>
              <span>·</span>
              <span>tool {approval.tool_name}</span>
            </div>
          </div>
        </div>

        {approval.request.path && (
          <div className="mt-3 rounded-lg border border-line bg-paper-deep/50 px-3 py-2 font-mono text-[12px] text-ink">
            <span className="eyebrow mr-2">path</span>
            {approval.request.path}
          </div>
        )}
        {approval.request.reason && <p className="mt-3 text-[13px] leading-relaxed text-ink-soft">{approval.request.reason}</p>}
        {approval.run_goal && (
          <div className="mt-2.5 text-[12.5px] leading-relaxed text-muted">
            <span className="eyebrow mr-2">why</span>
            <span className="text-ink-soft">{approval.run_goal}</span>
          </div>
        )}

        <div className="mt-4">
          <label className="field-label" htmlFor={`reason-${approval.id}`}>
            Note for the record (optional)
          </label>
          <input
            id={`reason-${approval.id}`}
            className="input"
            placeholder="e.g. allowed for this review, do not quote values"
            value={reason}
            onChange={(e) => setReason(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === 'Enter' && !e.metaKey && !e.ctrlKey) mutation.mutate('approve')
            }}
          />
        </div>
        {mutation.error && <div className="mt-3"><ErrorNote error={mutation.error} /></div>}
        <div className="mt-3.5 flex flex-wrap items-center gap-2">
          <button className="btn btn-accent" disabled={mutation.isPending} onClick={() => mutation.mutate('approve')}>
            <Check size={15} /> Approve &amp; resume
          </button>
          <button className="btn btn-danger" disabled={mutation.isPending} onClick={() => mutation.mutate('deny')}>
            <ShieldX size={15} /> Deny
          </button>
          <span className="ml-auto hidden font-mono text-[10.5px] text-faint sm:block">single-use capability · decision is audited</span>
        </div>
      </div>
    </div>
  )
}
