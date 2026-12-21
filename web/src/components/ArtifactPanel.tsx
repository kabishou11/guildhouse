import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Download, Eye, FileText } from 'lucide-react'
import { downloadWithAuth, get } from '../api'
import type { ArtifactDetail, ArtifactMeta, RunSummary } from '../types'
import { ErrorNote, Modal, Markdown, Spinner, fmtBytes, fmtTime, shortId } from './ui'

export function ArtifactViewer({ artifact, onClose }: { artifact: ArtifactMeta; onClose: () => void }) {
  const q = useQuery({
    queryKey: ['artifact', artifact.id],
    queryFn: () => get<ArtifactDetail>(`/api/v1/artifacts/${artifact.id}`),
  })
  const detail = q.data
  return (
    <Modal open onClose={onClose} title={<span className="flex items-center gap-2"><FileText size={18} /> {artifact.name}</span>} wide>
      <div className="mb-4 flex flex-wrap items-center gap-x-3 gap-y-1 font-mono text-[11px] text-muted">
        <span>{fmtBytes(artifact.size_bytes)}</span>
        <span>·</span>
        <span>{artifact.mime}</span>
        <span>·</span>
        <span title={artifact.sha256}>sha256 {artifact.sha256.slice(0, 20)}…</span>
        {artifact.created_at && (
          <>
            <span>·</span>
            <span>{fmtTime(artifact.created_at)}</span>
          </>
        )}
        <button className="btn btn-sm ml-auto" onClick={() => downloadWithAuth(`/api/v1/artifacts/${artifact.id}/raw`, artifact.name)}>
          <Download size={13} /> Download
        </button>
      </div>
      {q.isLoading && (
        <div className="flex items-center gap-2 py-8 text-[13px] text-muted">
          <Spinner /> Loading artifact…
        </div>
      )}
      {q.error && <ErrorNote error={q.error} />}
      {detail && detail.content !== null && detail.mime === 'text/markdown' && (
        <div className="rounded-xl border border-line bg-card-dim px-4 py-3">
          <Markdown text={detail.content} />
        </div>
      )}
      {detail && detail.content !== null && detail.mime !== 'text/markdown' && (
        <pre className="scroll-thin max-h-[55vh] overflow-auto rounded-xl bg-ink p-4 font-mono text-[12px] leading-relaxed text-paper">{detail.content}</pre>
      )}
      {detail && detail.content === null && <div className="text-[13px] text-muted">This artifact is binary and can only be downloaded.</div>}
    </Modal>
  )
}

export default function ArtifactPanel({
  artifacts,
  tree,
  onView,
}: {
  artifacts: ArtifactMeta[]
  tree: RunSummary[]
  onView?: (a: ArtifactMeta) => void
}) {
  const [viewing, setViewing] = useState<ArtifactMeta | null>(null)
  const agentByRun = new Map(tree.map((r) => [r.id, r.agent_name || 'agent']))
  if (!artifacts.length) {
    return (
      <div className="rounded-lg border border-dashed border-line-strong px-4 py-5 text-center text-[12.5px] text-muted">
        No deliverables yet. Agents publish files with <span className="mono text-ink">write_artifact</span> — never by editing the workspace.
      </div>
    )
  }
  return (
    <>
      <div className="space-y-2">
        {artifacts.map((a) => (
          <div key={a.id} className="gh-card-flat flex items-center gap-3 px-3.5 py-3">
            <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg border border-ink/70 bg-card">
              <FileText size={16} />
            </div>
            <div className="min-w-0 flex-1">
              <div className="truncate font-mono text-[12.5px] font-semibold text-ink">{a.name}</div>
              <div className="truncate font-mono text-[10.5px] text-muted">
                {fmtBytes(a.size_bytes)} · {a.mime} · by {agentByRun.get(a.run_id || '') || 'agent'} · sha {a.sha256.slice(0, 10)}…
              </div>
            </div>
            <button className="btn btn-sm" onClick={() => (onView ? onView(a) : setViewing(a))}>
              <Eye size={13} /> View
            </button>
            <button className="btn btn-ghost btn-sm !px-2" title="Download" onClick={() => downloadWithAuth(`/api/v1/artifacts/${a.id}/raw`, a.name)}>
              <Download size={14} />
            </button>
          </div>
        ))}
      </div>
      {viewing && <ArtifactViewer artifact={viewing} onClose={() => setViewing(null)} />}
    </>
  )
}
