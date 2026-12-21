import { useEffect, useMemo, useState } from 'react'
import type { ReactNode } from 'react'
import { Link } from 'react-router-dom'
import ReactMarkdown from 'react-markdown'
import remarkGfm from 'remark-gfm'
import {
  Ban,
  Check,
  CircleAlert,
  Clock,
  GitBranch,
  Hand,
  LoaderCircle,
  ShieldAlert,
  X,
} from 'lucide-react'
import type { LucideIcon } from 'lucide-react'
import type { BudgetTree, Flag, RunStatus } from '../types'

// ------------------------------------------------------------------ logo
export function Logo({ size = 34 }: { size?: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 64 64" aria-hidden="true" className="shrink-0">
      <rect width="64" height="64" rx="14" fill="#181511" />
      <path d="M13 51V28L32 13l19 15v23" fill="none" stroke="#f2ecdf" strokeWidth="4" strokeLinejoin="round" />
      <path d="M23 51V37h18v14" fill="none" stroke="#f2ecdf" strokeWidth="4" strokeLinecap="round" strokeLinejoin="round" />
      <circle cx="32" cy="31" r="4.5" fill="#d5472a" />
      <circle cx="21" cy="30" r="2.6" fill="#f2ecdf" />
      <circle cx="43" cy="30" r="2.6" fill="#f2ecdf" />
    </svg>
  )
}

// --------------------------------------------------------------- status
interface StatusMeta {
  label: string
  color: string
  icon: LucideIcon
}
export const STATUS_META: Record<string, StatusMeta> = {
  queued: { label: 'Queued', color: '#7b7160', icon: Clock },
  running: { label: 'Running', color: '#2b5a86', icon: LoaderCircle },
  waiting_approval: { label: 'Needs you', color: '#d5472a', icon: Hand },
  waiting_children: { label: 'Delegating', color: '#684a92', icon: GitBranch },
  completed: { label: 'Completed', color: '#2b6a4b', icon: Check },
  partial: { label: 'Partial', color: '#a56b14', icon: CircleAlert },
  failed: { label: 'Failed', color: '#b1351b', icon: X },
  cancelled: { label: 'Cancelled', color: '#7b7160', icon: Ban },
  approved: { label: 'Approved', color: '#2b6a4b', icon: Check },
  denied: { label: 'Denied', color: '#b1351b', icon: X },
  pending: { label: 'Pending', color: '#d5472a', icon: Hand },
  expired: { label: 'Expired', color: '#7b7160', icon: Clock },
  active: { label: 'Active', color: '#2b6a4b', icon: Check },
  paused: { label: 'Paused', color: '#7b7160', icon: Ban },
  broken: { label: 'Broken', color: '#b1351b', icon: ShieldAlert },
  verified: { label: 'Chain valid', color: '#2b6a4b', icon: Check },
  waiting: { label: 'Waiting', color: '#a56b14', icon: Clock },
  resolved: { label: 'Resolved', color: '#2b6a4b', icon: Check },
  archived: { label: 'Archived', color: '#7b7160', icon: Ban },
  sent: { label: 'Sent', color: '#2b6a4b', icon: Check },
  sending: { label: 'Sending', color: '#2b5a86', icon: LoaderCircle },
  replied: { label: 'Replied', color: '#2b6a4b', icon: Check },
  ignored: { label: 'Ignored', color: '#7b7160', icon: Ban },
  received: { label: 'Received', color: '#2b5a86', icon: Clock },
  done: { label: 'Done', color: '#2b6a4b', icon: Check },
}

export function statusColor(status: string): string {
  return STATUS_META[status]?.color || '#7b7160'
}

export function StatusStamp({ status, size = 'md', label }: { status: string; size?: 'md' | 'lg'; label?: string }) {
  const meta = STATUS_META[status] || { label: status, color: '#7b7160', icon: Clock }
  const Icon = meta.icon
  const spinning = status === 'running'
  return (
    <span
      className={`stamp ${size === 'lg' ? 'stamp-lg' : ''}`}
      style={{ color: meta.color, borderColor: meta.color }}
      title={status}
    >
      <Icon size={size === 'lg' ? 14 : 11} strokeWidth={2.6} className={spinning ? 'spin' : undefined} />
      <span>{label || meta.label}</span>
    </span>
  )
}

// --------------------------------------------------------------- avatar
const AVATAR_TINTS = ['#d5472a', '#2b6a4b', '#2b5a86', '#684a92', '#a56b14', '#ad3a68']

export function initials(name: string): string {
  const parts = name.replace(/[-_]+/g, ' ').trim().split(/\s+/)
  if (parts.length === 1) return parts[0].slice(0, 2).toUpperCase()
  return (parts[0][0] + parts[1][0]).toUpperCase()
}

export function tintFor(name: string): string {
  let hash = 0
  for (let i = 0; i < name.length; i++) hash = (hash * 31 + name.charCodeAt(i)) >>> 0
  return AVATAR_TINTS[hash % AVATAR_TINTS.length]
}

export function Avatar({ name, size = 34, title }: { name: string; size?: number; title?: string }) {
  const tint = tintFor(name)
  return (
    <span
      className="inline-flex shrink-0 items-center justify-center rounded-[8px] font-mono font-semibold"
      style={{
        width: size,
        height: size,
        fontSize: Math.max(10, size * 0.36),
        color: tint,
        background: `${tint}1a`,
        border: `1.5px solid ${tint}`,
        transform: 'rotate(-2deg)',
      }}
      title={title || name}
    >
      {initials(name)}
    </span>
  )
}

// --------------------------------------------------------------- format
export function fmtCost(value: number | null | undefined, digits?: number): string {
  const v = Number(value || 0)
  if (v === 0) return '$0.00'
  if (digits !== undefined) return `$${v.toFixed(digits)}`
  if (v < 0.01) return `$${v.toFixed(4)}`
  if (v < 1) return `$${v.toFixed(3)}`
  return `$${v.toFixed(2)}`
}

export function fmtTokens(n: number | null | undefined): string {
  const v = Number(n || 0)
  if (v >= 1_000_000) return `${(v / 1_000_000).toFixed(1)}M`
  if (v >= 10_000) return `${(v / 1000).toFixed(0)}k`
  if (v >= 1000) return `${(v / 1000).toFixed(1)}k`
  return String(v)
}

export function fmtBytes(n: number): string {
  if (n < 1024) return `${n} B`
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`
  return `${(n / 1024 / 1024).toFixed(1)} MB`
}

export function fmtTime(iso: string | null | undefined): string {
  if (!iso) return '—'
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return iso
  return d.toLocaleString(undefined, { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' })
}

export function fmtClock(iso: string | null | undefined): string {
  if (!iso) return '—'
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return iso
  return d.toLocaleTimeString(undefined, { hour: '2-digit', minute: '2-digit', second: '2-digit' })
}

export function timeAgo(iso: string | null | undefined): string {
  if (!iso) return '—'
  const t = new Date(iso).getTime()
  if (Number.isNaN(t)) return iso
  const s = Math.max(0, Math.round((Date.now() - t) / 1000))
  if (s < 5) return 'just now'
  if (s < 60) return `${s}s ago`
  const m = Math.round(s / 60)
  if (m < 60) return `${m}m ago`
  const h = Math.round(m / 60)
  if (h < 24) return `${h}h ago`
  const d = Math.round(h / 24)
  return `${d}d ago`
}

export function fmtDuration(ms: number | null | undefined): string {
  const v = Number(ms || 0)
  if (v < 1000) return `${v}ms`
  const s = v / 1000
  if (s < 60) return `${s.toFixed(1)}s`
  return `${Math.floor(s / 60)}m ${Math.round(s % 60)}s`
}

export function shortId(id: string): string {
  return id.length > 14 ? `${id.slice(0, 10)}…` : id
}

// --------------------------------------------------------------- markdown
export function Markdown({ text, className = '' }: { text: string; className?: string }) {
  return (
    <div className={`prose-gh ${className}`}>
      <ReactMarkdown
        remarkPlugins={[remarkGfm]}
        components={{
          a: ({ children, ...props }) => (
            <a {...props} target="_blank" rel="noreferrer noopener">
              {children}
            </a>
          ),
        }}
      >
        {text || ''}
      </ReactMarkdown>
    </div>
  )
}

// --------------------------------------------------------------- layout bits
export function PageHeader({
  eyebrow,
  title,
  lede,
  actions,
}: {
  eyebrow: string
  title: ReactNode
  lede?: ReactNode
  actions?: ReactNode
}) {
  return (
    <div className="mb-7 flex flex-col gap-4 sm:flex-row sm:items-end sm:justify-between">
      <div className="max-w-3xl">
        <div className="eyebrow mb-2.5 flex items-center gap-2">
          <span className="inline-block h-[7px] w-[7px] rotate-45 bg-accent" />
          {eyebrow}
        </div>
        <h1 className="display text-[34px] sm:text-[42px] text-ink">{title}</h1>
        {lede && <p className="mt-3 max-w-2xl text-[14.5px] leading-relaxed text-ink-soft">{lede}</p>}
      </div>
      {actions && <div className="flex shrink-0 flex-wrap items-center gap-2">{actions}</div>}
    </div>
  )
}

export function SectionTitle({
  children,
  right,
  className = '',
}: {
  children: ReactNode
  right?: ReactNode
  className?: string
}) {
  return (
    <div className={`mb-3 flex items-center justify-between gap-3 ${className}`}>
      <h2 className="eyebrow !text-ink">{children}</h2>
      {right}
    </div>
  )
}

export function EmptyState({ icon, title, body, action }: { icon?: ReactNode; title: string; body?: ReactNode; action?: ReactNode }) {
  return (
    <div className="flex flex-col items-center justify-center rounded-xl border border-dashed border-line-strong bg-card/50 px-6 py-10 text-center">
      {icon && <div className="mb-3 text-faint">{icon}</div>}
      <div className="font-display text-[19px] text-ink">{title}</div>
      {body && <div className="mt-1.5 max-w-md text-[13px] leading-relaxed text-muted">{body}</div>}
      {action && <div className="mt-4">{action}</div>}
    </div>
  )
}

export function ErrorNote({ error }: { error: unknown }) {
  if (!error) return null
  const message = error instanceof Error ? error.message : String(error)
  return (
    <div className="flex items-start gap-2 rounded-lg border border-accent/50 bg-accent/8 px-3.5 py-2.5 text-[13px] text-accent-deep">
      <ShieldAlert size={15} className="mt-0.5 shrink-0" />
      <span className="break-words">{message}</span>
    </div>
  )
}

export function Spinner({ size = 16, className = '' }: { size?: number; className?: string }) {
  return <LoaderCircle size={size} className={`spin ${className}`} />
}

// --------------------------------------------------------------- modal
export function Modal({
  open,
  onClose,
  title,
  children,
  wide = false,
}: {
  open: boolean
  onClose: () => void
  title: ReactNode
  children: ReactNode
  wide?: boolean
}) {
  useEffect(() => {
    if (!open) return
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose()
    }
    window.addEventListener('keydown', onKey)
    document.body.style.overflow = 'hidden'
    return () => {
      window.removeEventListener('keydown', onKey)
      document.body.style.overflow = ''
    }
  }, [open, onClose])
  if (!open) return null
  return (
    <div className="overlay" onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
      <div className={`gh-card fade-up my-auto w-full ${wide ? 'max-w-3xl' : 'max-w-xl'}`} role="dialog" aria-modal="true">
        <div className="flex items-center justify-between gap-4 border-b border-line px-5 py-3.5">
          <div className="font-display text-[19px] text-ink">{title}</div>
          <button className="btn btn-ghost btn-sm !px-2" onClick={onClose} aria-label="Close">
            <X size={16} />
          </button>
        </div>
        <div className="scroll-thin max-h-[72vh] overflow-y-auto px-5 py-4">{children}</div>
      </div>
    </div>
  )
}

// --------------------------------------------------------------- cost bar
export function CostBar({ budget, compact = false }: { budget: BudgetTree; compact?: boolean }) {
  const cap = Math.max(budget.cap_usd, 1e-9)
  const spentPct = Math.min(100, (budget.spent_usd / cap) * 100)
  const reservedPct = Math.min(100 - spentPct, (budget.reserved_usd / cap) * 100)
  const danger = budget.stop_flag || (spentPct + reservedPct >= 80 && spentPct + reservedPct < 100)
  return (
    <div>
      <div className="flex items-baseline justify-between gap-2 font-mono text-[11px]">
        <span className="font-semibold text-ink">
          {fmtCost(budget.spent_usd, 4)}
          <span className="font-normal text-muted"> / {fmtCost(budget.cap_usd, 2)}</span>
        </span>
        {!compact && (
          <span className="text-muted">
            {budget.reserved_usd > 0 ? `+${fmtCost(budget.reserved_usd, 4)} reserved · ` : ''}
            {spentPct.toFixed(0)}% used
          </span>
        )}
      </div>
      <div className="mt-1.5 flex h-[9px] w-full overflow-hidden rounded-full border border-ink/70 bg-paper-deep" title="spent / reserved / cap">
        <div style={{ width: `${spentPct}%`, background: budget.stop_flag ? '#b1351b' : danger ? '#a56b14' : '#2b6a4b' }} />
        <div className="hatch" style={{ width: `${reservedPct}%` }} />
      </div>
      {!compact && budget.stop_flag && (
        <div className="mt-1.5 font-mono text-[10.5px] uppercase tracking-wider text-accent-deep">
          budget stop: {budget.stop_reason || 'exhausted'}
        </div>
      )}
    </div>
  )
}

// --------------------------------------------------------------- flags
export function FlagChips({ flags, max = 6 }: { flags: Flag[]; max?: number }) {
  if (!flags?.length) return null
  const shown = flags.slice(0, max)
  return (
    <div className="flex flex-wrap items-center gap-1.5">
      <span className="stamp stamp-straight !border-rose !text-rose">UNTRUSTED · {flags.length}</span>
      {shown.map((f, i) => (
        <span key={i} className="tag !border-rose/40 !text-rose" title={f.excerpt}>
          {f.pattern}
        </span>
      ))}
      {flags.length > max && <span className="text-[11px] text-muted">+{flags.length - max}</span>}
    </div>
  )
}

// --------------------------------------------------------------- misc
export function CopyButton({ text, label = 'Copy' }: { text: string; label?: string }) {
  const [done, setDone] = useState(false)
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(text)
      setDone(true)
      setTimeout(() => setDone(false), 1400)
    } catch {
      /* clipboard unavailable */
    }
  }
  return (
    <button className="btn btn-ghost btn-sm" onClick={copy} title="Copy to clipboard">
      {done ? <Check size={12} /> : null}
      {done ? 'Copied' : label}
    </button>
  )
}

/** Renders a search snippet where matched ranges are wrapped in [brackets]. */
export function Snippet({ text }: { text: string }) {
  const parts = useMemo(() => {
    const out: ReactNode[] = []
    const re = /\[([^\]]+)\]/g
    let last = 0
    let m: RegExpExecArray | null
    let key = 0
    while ((m = re.exec(text || '')) !== null) {
      if (m.index > last) out.push(<span key={key++}>{text.slice(last, m.index)}</span>)
      out.push(
        <mark key={key++} className="gh-mark">
          {m[1]}
        </mark>,
      )
      last = m.index + m[0].length
    }
    if (last < (text || '').length) out.push(<span key={key++}>{text.slice(last)}</span>)
    return out
  }, [text])
  return <span className="whitespace-pre-wrap break-words">{parts}</span>
}

export function ToolBadge({ tool }: { tool: string }) {
  return <span className="tag !font-mono !text-[10.5px]">{tool}</span>
}

export function runIsActive(status: RunStatus): boolean {
  return status === 'queued' || status === 'running' || status === 'waiting_approval' || status === 'waiting_children'
}

export function IconLink({ to, children }: { to: string; children: ReactNode }) {
  return (
    <Link to={to} className="gh-link inline-flex items-center gap-1 text-[13px]">
      {children}
    </Link>
  )
}
