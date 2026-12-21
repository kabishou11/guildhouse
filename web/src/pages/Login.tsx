import { useState } from 'react'
import type { FormEvent } from 'react'
import { ArrowRight, GitBranch, KeyRound, Lock, ScrollText } from 'lucide-react'
import { setToken, verifyToken } from '../api'
import { Logo, Spinner } from '../components/ui'

export default function Login({ onAuthed }: { onAuthed: () => void }) {
  const [token, setTokenValue] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)

  const submit = async (e: FormEvent) => {
    e.preventDefault()
    const value = token.trim()
    if (!value) {
      setError('Paste the owner token printed by `guild init`, `guild serve` or `guild demo`.')
      return
    }
    setBusy(true)
    setError('')
    try {
      const ok = await verifyToken(value)
      if (!ok) {
        setError('That token was not accepted. Check `guild token` in your data directory.')
        return
      }
      setToken(value)
      onAuthed()
    } catch {
      setError('Cannot reach the Guildhouse server. Is it still running?')
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="paper-bg flex min-h-screen flex-col">
      <div className="mx-auto flex w-full max-w-6xl flex-1 flex-col px-5 py-5 sm:px-8">
        <header className="flex items-center justify-between">
          <div className="flex items-center gap-2.5">
            <Logo size={34} />
            <div className="leading-tight">
              <div className="display text-[19px] text-ink">Guildhouse</div>
              <div className="eyebrow !text-[9px]">governed agent office</div>
            </div>
          </div>
          <span className="font-mono text-[10.5px] uppercase tracking-widest text-muted">local-first · Apache-2.0</span>
        </header>

        <main className="grid flex-1 items-center gap-10 py-10 lg:grid-cols-[1.15fr_0.85fr] lg:gap-16">
          <section className="relative">
            <div className="pointer-events-none absolute right-4 -top-24 hidden h-44 w-44 rotate-6 items-center justify-center rounded-2xl border-2 border-accent/70 text-center lg:flex">
              <div className="rotate-[-8deg] font-mono text-[10px] uppercase leading-relaxed tracking-[0.2em] text-accent">
                chartered
                <br />
                <span className="font-display text-[30px] normal-case italic tracking-normal">Seal</span>
                <br />
                of the office
              </div>
            </div>
            <div className="eyebrow mb-4 flex items-center gap-2">
              <span className="inline-block h-[7px] w-[7px] rotate-45 bg-accent" />
              The office is open
            </div>
            <h1 className="display max-w-[13ch] text-[48px] leading-[0.95] text-ink sm:text-[64px] lg:text-[72px]">
              Where long-lived agents <span className="display-italic text-accent">hold office.</span>
            </h1>
            <p className="mt-6 max-w-xl text-[15.5px] leading-relaxed text-ink-soft">
              Guildhouse is a self-hosted runtime for AI agent teams. Every agent works under a versioned charter, hands bounded work to
              teammates with a fresh context, and leaves a receipt for every decision.
            </p>
            <div className="mt-8 grid max-w-xl gap-3 sm:grid-cols-3">
              {[
                { icon: ScrollText, title: 'Chartered agents', body: 'Durable identity, domain and scope. New versions never rewrite history.' },
                { icon: GitBranch, title: 'Bounded delegation', body: 'Fresh-context children, parallel fan-out, shared hard budget caps.' },
                { icon: Lock, title: 'Receipts by default', body: 'Read-only tools, approvals, hash-chained audit, gap-free event log.' },
              ].map(({ icon: Icon, title, body }) => (
                <div key={title} className="gh-card-flat px-3.5 py-3">
                  <Icon size={16} className="text-accent" />
                  <div className="mt-2 text-[13px] font-semibold text-ink">{title}</div>
                  <div className="mt-1 text-[12px] leading-snug text-muted">{body}</div>
                </div>
              ))}
            </div>
          </section>

          <section className="w-full">
            <form onSubmit={submit} className="gh-card relative mx-auto w-full max-w-md px-6 py-6 sm:px-7 sm:py-7">
              <div className="mb-5 flex items-center gap-3">
                <span className="flex h-10 w-10 items-center justify-center rounded-lg border border-ink bg-ink text-paper">
                  <KeyRound size={18} />
                </span>
                <div>
                  <h2 className="font-display text-[24px] leading-none text-ink">Owner sign-in</h2>
                  <p className="mt-1.5 text-[12.5px] text-muted">The control plane is token-gated, even on localhost.</p>
                </div>
              </div>
              <label className="field-label" htmlFor="owner-token">
                Owner token
              </label>
              <input
                id="owner-token"
                name="token"
                className="input mono !text-[12.5px]"
                type="password"
                autoFocus
                autoComplete="off"
                spellCheck={false}
                placeholder="paste token from guildhouse data dir"
                value={token}
                onChange={(e) => setTokenValue(e.target.value)}
              />
              {error && (
                <div className="mt-3 rounded-lg border border-accent/45 bg-accent/8 px-3 py-2 text-[12.5px] leading-snug text-accent-deep">{error}</div>
              )}
              <button type="submit" className="btn btn-accent mt-4 w-full !py-2.5" disabled={busy}>
                {busy ? <Spinner size={15} /> : <ArrowRight size={15} />} Unlock the office
              </button>
              <div className="mt-5 border-t border-line pt-4 font-mono text-[11px] leading-relaxed text-muted">
                <div>
                  <span className="text-ink">guild init</span> · <span className="text-ink">guild serve</span> · <span className="text-ink">guild demo</span>
                </div>
                <div className="mt-1">Find it again with <span className="text-ink">guild token</span> or in <span className="text-ink">&lt;data&gt;/token</span>.</div>
                <div className="mt-1 text-faint">Demo uses ~/.guildhouse/demo as its data directory.</div>
              </div>
            </form>
            <p className="mx-auto mt-4 max-w-md text-center font-mono text-[10.5px] uppercase tracking-widest text-faint">
              no cloud · no telemetry · one bearer token
            </p>
          </section>
        </main>

        <footer className="flex flex-wrap items-center justify-between gap-2 border-t border-line py-4 font-mono text-[10.5px] text-muted">
          <span>Guildhouse v0.1 · long-lived agents. bounded delegation. receipts for everything.</span>
          <span>read-only tools · approvals · hash-chained audit</span>
        </footer>
      </div>
    </div>
  )
}
