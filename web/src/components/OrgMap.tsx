import { useMemo } from 'react'
import { useNavigate } from 'react-router-dom'
import { Users } from 'lucide-react'
import type { OrgGraph } from '../types'
import { EmptyState } from './ui'

const NODE_W = 164
const NODE_H = 62
const GAP_X = 28
const GAP_Y = 62

export default function OrgMap({ graph }: { graph: OrgGraph }) {
  const navigate = useNavigate()
  const layout = useMemo(() => {
    const nodes = graph.nodes
    if (!nodes.length) return null
    const byName = new Map(nodes.map((n) => [n.name, n]))
    const incoming = new Map<string, string[]>()
    for (const e of graph.edges) {
      if (!e.target) continue
      const list = incoming.get(e.target) || []
      list.push(e.source)
      incoming.set(e.target, list)
    }
    const layer = new Map<string, number>()
    const roots = nodes.filter((n) => !incoming.get(n.id)?.length)
    const queue = roots.length ? roots.map((n) => n.name) : [nodes[0].name]
    for (const r of queue) layer.set(r, 0)
    let guard = 0
    while (queue.length && guard++ < 500) {
      const cur = queue.shift()!
      const curNode = byName.get(cur)
      if (!curNode) continue
      const nextLayer = (layer.get(cur) || 0) + 1
      for (const role of curNode.delegates) {
        if (byName.has(role) && !layer.has(role)) {
          layer.set(role, nextLayer)
          queue.push(role)
        }
      }
    }
    // Unreached nodes (cycles / missing links) go on their own bottom row.
    const maxLayer = Math.max(0, ...[...layer.values()])
    for (const n of nodes) if (!layer.has(n.name)) layer.set(n.name, maxLayer + 1)
    const rows = new Map<number, string[]>()
    for (const n of nodes) {
      const l = layer.get(n.name)!
      const arr = rows.get(l) || []
      arr.push(n.name)
      rows.set(l, arr)
    }
    const sortedLayers = [...rows.keys()].sort((a, b) => a - b)
    const maxCols = Math.max(...sortedLayers.map((l) => rows.get(l)!.length))
    const width = Math.max(520, maxCols * NODE_W + (maxCols - 1) * GAP_X + 48)
    const height = sortedLayers.length * NODE_H + (sortedLayers.length - 1) * GAP_Y + 36
    const pos = new Map<string, { x: number; y: number; layer: number }>()
    sortedLayers.forEach((l, rowIdx) => {
      const names = rows.get(l)!
      const totalW = names.length * NODE_W + (names.length - 1) * GAP_X
      const startX = (width - totalW) / 2
      names.forEach((name, colIdx) => {
        pos.set(name, { x: startX + colIdx * (NODE_W + GAP_X), y: 18 + rowIdx * (NODE_H + GAP_Y), layer: l })
      })
    })
    const edges = graph.edges
      .filter((e) => e.target && pos.has(e.source_name) && pos.has(e.target_name))
      .map((e) => {
        const a = pos.get(e.source_name)!
        const b = pos.get(e.target_name)!
        const x1 = a.x + NODE_W - 26
        const y1 = a.y + NODE_H
        const x2 = b.x + 26
        const y2 = b.y
        const bend = Math.max(28, Math.abs(y2 - y1) * 0.45)
        return { key: `${e.source}-${e.target}`, d: `M ${x1} ${y1} C ${x1} ${y1 + bend}, ${x2} ${y2 - bend}, ${x2} ${y2}`, a, b }
      })
    const missing = graph.edges.filter((e) => !e.target)
    return { width, height, pos, edges, missing, byName }
  }, [graph])

  if (!layout) {
    return (
      <EmptyState
        icon={<Users size={26} />}
        title="No agents in the office yet"
        body="Create your first chartered agent, or run `guild demo` to see a three-agent team in action."
      />
    )
  }
  return (
    <div className="min-w-0">
      <div className="overflow-x-auto scroll-thin">
        <svg viewBox={`0 0 ${layout.width} ${layout.height}`} style={{ width: '100%', minWidth: Math.min(layout.width, 520), height: 'auto' }} role="img" aria-label="Agent delegation graph">
          <defs>
            <marker id="gh-arrow" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">
              <path d="M 0 1 L 9 5 L 0 9" fill="none" stroke="#181511" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" />
            </marker>
          </defs>
          {layout.edges.map((e) => (
            <path key={e.key} d={e.d} fill="none" stroke="rgba(24,21,17,0.42)" strokeWidth="1.4" strokeDasharray="4 4" markerEnd="url(#gh-arrow)" />
          ))}
          {graph.nodes.map((n) => {
            const p = layout.pos.get(n.name)
            if (!p) return null
            const busy = n.status === 'active' && n.stats.runs_active > 0
            const paused = n.status === 'paused'
            return (
              <g key={n.id} transform={`translate(${p.x}, ${p.y})`} style={{ cursor: 'pointer' }} onClick={() => navigate(`/agents/${n.name}`)}>
                {busy && (
                  <rect x="-4" y="-4" width={NODE_W + 8} height={NODE_H + 8} rx="14" fill="none" stroke="#d5472a" strokeWidth="2" opacity="0.8">
                    <animate attributeName="opacity" values="0.85;0.25;0.85" dur="1.8s" repeatCount="indefinite" />
                  </rect>
                )}
                <rect width={NODE_W} height={NODE_H} rx="10" fill={paused ? '#f2ecdf' : '#fbf8f1'} stroke="#181511" strokeWidth="1.5" />
                <rect x="0" y="0" width="6" height={NODE_H} rx="3" fill={paused ? '#b7a98f' : busy ? '#d5472a' : '#2b6a4b'} />
                <text x="16" y="25" fontFamily="'IBM Plex Mono', monospace" fontSize="12.5" fontWeight="600" fill="#181511">
                  {n.name}
                </text>
                <text x="16" y="43" fontFamily="'IBM Plex Sans Variable', sans-serif" fontSize="10.5" fill="#7b7160">
                  {(n.title || '').slice(0, 22)}
                </text>
                <circle cx={NODE_W - 15} cy="17" r="3.5" fill={paused ? '#a1957f' : busy ? '#d5472a' : '#2b6a4b'} />
                <text x="16" y="56" fontFamily="'IBM Plex Mono', monospace" fontSize="8.5" fill="#a1957f" letterSpacing="0.06em">
                  {busy ? `${n.stats.runs_active} ACTIVE` : paused ? 'PAUSED' : n.stats.runs_total > 0 ? `${n.stats.runs_total} RUNS` : 'IDLE'}
                </text>
              </g>
            )
          })}
        </svg>
      </div>
      <div className="mt-1 flex flex-wrap items-center gap-x-4 gap-y-1.5 font-mono text-[10.5px] text-muted">
        <span className="inline-flex items-center gap-1.5">
          <span className="inline-block h-2 w-2 rounded-full bg-green" /> active / idle
        </span>
        <span className="inline-flex items-center gap-1.5">
          <span className="inline-block h-2 w-2 rounded-full bg-accent" /> working now
        </span>
        <span className="inline-flex items-center gap-1.5">
          <span className="inline-block h-px w-5 border-t border-dashed border-ink/50" /> may delegate to
        </span>
        {layout.missing.length > 0 && (
          <span className="text-accent-deep">
            missing roles: {layout.missing.map((m) => m.target_name).join(', ')}
          </span>
        )}
      </div>
    </div>
  )
}
