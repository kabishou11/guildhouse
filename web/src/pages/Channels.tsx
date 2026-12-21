import { useState } from 'react'
import { Link } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  AtSign,
  Hash,
  MessageSquare,
  Plus,
  RefreshCw,
  Send,
  ShieldCheck,
  Trash2,
  X,
} from 'lucide-react'
import { api, get, patch, post } from '../api'
import type {
  Agent,
  ChannelAddress,
  ChannelCandidate,
  ChannelInfo,
  ChannelProvider,
  InboxRow,
  Membership,
  OutboxRow,
} from '../types'
import {
  Avatar,
  CopyButton,
  EmptyState,
  ErrorNote,
  PageHeader,
  SectionTitle,
  Spinner,
  StatusStamp,
  fmtTime,
  shortId,
  timeAgo,
} from '../components/ui'

const PROVIDERS: { value: ChannelProvider; label: string; blurb: string }[] = [
  { value: 'mock', label: 'Mock simulator', blurb: 'Offline — simulate inbound messages in this page' },
  { value: 'slack', label: 'Slack', blurb: 'Events API ingress + chat.postMessage egress' },
  { value: 'feishu', label: 'Feishu / Lark', blurb: 'Event subscription (verification token) + IM reply' },
  { value: 'webhook', label: 'Webhook bridge', blurb: 'HMAC-signed JSON bridge to your own gateway' },
]

function policyLabel(m: Membership): string {
  return `${m.trigger_policy} · reply ${m.reply_policy} · outbound ${m.outbound_policy}`
}

function Workspace({ channel, agents }: { channel: ChannelInfo; agents: Agent[] }) {
  const cid = channel.id
  const qc = useQueryClient()
  const membershipsQ = useQuery({ queryKey: ['memberships', cid], queryFn: () => get<{ memberships: Membership[] }>('/api/v1/memberships', { channel_id: cid }), refetchInterval: 4000 })
  const candidatesQ = useQuery({ queryKey: ['candidates', cid], queryFn: () => get<{ candidates: ChannelCandidate[] }>(`/api/v1/channels/${cid}/candidates`), refetchInterval: 5000 })
  const addressesQ = useQuery({ queryKey: ['addresses', cid], queryFn: () => get<{ addresses: ChannelAddress[] }>(`/api/v1/channels/${cid}/addresses`) })
  const inboxQ = useQuery({ queryKey: ['inbox', cid], queryFn: () => get<{ inbox: InboxRow[] }>(`/api/v1/channels/${cid}/inbox`, { limit: 20 }), refetchInterval: 3000 })
  const outboxQ = useQuery({ queryKey: ['outbox', cid], queryFn: () => get<{ outbox: OutboxRow[] }>(`/api/v1/channels/${cid}/outbox`, { limit: 20 }), refetchInterval: 3000 })

  const memberships = membershipsQ.data?.memberships || []
  const candidates = candidatesQ.data?.candidates || []
  const addresses = addressesQ.data?.addresses || []
  const inbox = inboxQ.data?.inbox || []
  const outbox = outboxQ.data?.outbox || []

  const [showNewMem, setShowNewMem] = useState(false)
  const [convId, setConvId] = useState('')
  const [convName, setConvName] = useState('')
  const [convKind, setConvKind] = useState<'group' | 'dm'>('group')
  const [agent, setAgent] = useState('')
  const [purpose, setPurpose] = useState('')
  const [role, setRole] = useState('')
  const [guidance, setGuidance] = useState('')
  const [triggerPolicy, setTriggerPolicy] = useState('mention')
  const [replyPolicy, setReplyPolicy] = useState('final_only')
  const [outboundPolicy, setOutboundPolicy] = useState('reply_only')
  const [trustDomain, setTrustDomain] = useState('external')
  const [memErr, setMemErr] = useState('')

  const [simConv, setSimConv] = useState('')
  const [simSender, setSimSender] = useState('Simulated guest')
  const [simBody, setSimBody] = useState('')
  const [simMentions, setSimMentions] = useState<string[]>([])
  const [simResult, setSimResult] = useState<string>('')
  const [simErr, setSimErr] = useState('')

  const [addrAgent, setAddrAgent] = useState('')
  const [addrExt, setAddrExt] = useState('')
  const [addrErr, setAddrErr] = useState('')

  const invalidate = () => {
    for (const key of ['memberships', 'candidates', 'addresses', 'inbox', 'outbox']) qc.invalidateQueries({ queryKey: [key, cid] })
    qc.invalidateQueries({ queryKey: ['channels'] })
    qc.invalidateQueries({ queryKey: ['audit'] })
  }

  const createMem = useMutation({
    mutationFn: () =>
      post<Membership>('/api/v1/memberships', {
        channel: cid, external_conversation_id: convId.trim(), display_name: convName.trim(), conversation_kind: convKind, agent,
        purpose: purpose.trim(), role: role.trim(), guidance: guidance.trim(),
        trigger_policy: triggerPolicy, reply_policy: replyPolicy, outbound_policy: outboundPolicy, trust_domain: trustDomain.trim() || 'external',
      }),
    onSuccess: () => {
      setShowNewMem(false)
      setConvId(''); setConvName(''); setPurpose(''); setRole(''); setGuidance(''); setMemErr('')
      invalidate()
    },
  })
  const toggleMem = useMutation({
    mutationFn: ({ id, status }: { id: string; status: 'active' | 'paused' }) => patch(`/api/v1/memberships/${id}`, { status }),
    onSuccess: invalidate,
  })
  const delMem = useMutation({ mutationFn: (id: string) => api(`/api/v1/memberships/${id}`, { method: 'DELETE' }), onSuccess: invalidate })
  const simulate = useMutation({
    mutationFn: () =>
      post<Record<string, any>>(`/api/v1/channels/${cid}/simulate-inbound`, {
        conversation_id: simConv.trim(), sender_name: simSender.trim() || 'Guest', body: simBody.trim(), mentions: simMentions,
        display_name: memberships.find((m) => m.external_conversation_id === simConv.trim())?.display_name || '',
        conversation_kind: memberships.find((m) => m.external_conversation_id === simConv.trim())?.conversation_kind || 'group',
      }),
    onSuccess: (res) => {
      setSimErr('')
      setSimBody('')
      setSimResult(
        res.status === 'queued'
          ? `Queued → message ${shortId(res.message_id)} → agent ${res.agent}${res.flags ? ` · ${res.flags} untrusted flag(s)` : ''}`
          : res.status === 'ignored'
            ? `Ignored (${res.reason})${res.candidate ? ' · conversation recorded as candidate' : ''}`
            : `Status: ${res.status}`,
      )
      invalidate()
    },
    onError: (err) => setSimErr(err instanceof Error ? err.message : String(err)),
  })
  const retryOutbox = useMutation({ mutationFn: (id: string) => post(`/api/v1/outbox/${id}/retry`), onSuccess: invalidate })
  const addAddress = useMutation({
    mutationFn: () => post(`/api/v1/channels/${cid}/addresses`, { agent: addrAgent, external_id: addrExt.trim(), display_name: '' }),
    onSuccess: () => { setAddrAgent(''); setAddrExt(''); setAddrErr(''); invalidate() },
    onError: (err) => setAddrErr(err instanceof Error ? err.message : String(err)),
  })
  const removeAddress = useMutation({ mutationFn: (agent: string) => api(`/api/v1/channels/${cid}/addresses/${agent}`, { method: 'DELETE' }), onSuccess: invalidate })

  const startMembershipFromCandidate = (c: ChannelCandidate) => {
    setShowNewMem(true)
    setConvId(c.external_conversation_id)
    setConvName(c.display_name)
    setConvKind(c.conversation_kind === 'dm' ? 'dm' : 'group')
    setMemErr('')
  }
  const submitMembership = () => {
    if (!convId.trim() || !agent) {
      setMemErr('Conversation id and agent are required.')
      return
    }
    setMemErr('')
    createMem.mutate()
  }
  const submitSim = () => {
    if (!simConv.trim() || simBody.trim().length < 1) {
      setSimErr('Pick a conversation and write a message first.')
      return
    }
    setSimErr('')
    simResult && setSimResult('')
    simulate.mutate()
  }
  const isMock = channel.provider === 'mock'

  return (
    <div className="grid gap-5 xl:grid-cols-[1.08fr_0.92fr]">
      <div className="min-w-0 space-y-5">
        {/* memberships */}
        <section className="gh-card px-5 py-5">
          <SectionTitle
            right={
              <button className="btn btn-sm" onClick={() => { setShowNewMem((v) => !v); setMemErr(''); if (agents.length && !agent) setAgent(agents[0].name) }}>
                {showNewMem ? <X size={12} /> : <Plus size={12} />} {showNewMem ? 'Close' : 'New membership'}
              </button>
            }
          >
            <span className="inline-flex items-center gap-1.5"><ShieldCheck size={12} /> Conversation memberships</span>
          </SectionTitle>

          {showNewMem && (
            <div className="fade-up mb-4 rounded-xl border border-ink/25 bg-paper-deep/35 px-4 py-4">
              <div className="grid gap-3 sm:grid-cols-2">
                <div>
                  <label className="field-label" htmlFor="mem-conv">Conversation id</label>
                  <input id="mem-conv" className="input mono !text-[12.5px]" placeholder="C123 / oc_… / room-9" value={convId} onChange={(e) => setConvId(e.target.value)} />
                </div>
                <div>
                  <label className="field-label" htmlFor="mem-name">Display name</label>
                  <input id="mem-name" className="input" placeholder="Ops room" value={convName} onChange={(e) => setConvName(e.target.value)} />
                </div>
                <div>
                  <label className="field-label" htmlFor="mem-agent">Agent (interface agent)</label>
                  <select id="mem-agent" className="select" value={agent} onChange={(e) => setAgent(e.target.value)}>
                    <option value="">Select…</option>
                    {agents.map((a) => (
                      <option key={a.id} value={a.name}>{a.name} — {a.title}</option>
                    ))}
                  </select>
                </div>
                <div className="grid grid-cols-2 gap-3">
                  <div>
                    <label className="field-label" htmlFor="mem-kind">Kind</label>
                    <select id="mem-kind" className="select" value={convKind} onChange={(e) => setConvKind(e.target.value as 'group' | 'dm')}>
                      <option value="group">group</option>
                      <option value="dm">dm</option>
                    </select>
                  </div>
                  <div>
                    <label className="field-label" htmlFor="mem-trust">Trust domain</label>
                    <input id="mem-trust" className="input mono !text-[12.5px]" value={trustDomain} onChange={(e) => setTrustDomain(e.target.value)} />
                  </div>
                </div>
                <div className="sm:col-span-2">
                  <label className="field-label" htmlFor="mem-purpose">Purpose in this conversation</label>
                  <input id="mem-purpose" className="input" placeholder="Why does this agent exist in this conversation?" value={purpose} onChange={(e) => setPurpose(e.target.value)} />
                </div>
                <div>
                  <label className="field-label" htmlFor="mem-role">Role</label>
                  <input id="mem-role" className="input" placeholder="Answer ops questions; escalate bugs" value={role} onChange={(e) => setRole(e.target.value)} />
                </div>
                <div>
                  <label className="field-label" htmlFor="mem-guide">Guidance</label>
                  <input id="mem-guide" className="input" placeholder="Only reply when mentioned; never share other chats" value={guidance} onChange={(e) => setGuidance(e.target.value)} />
                </div>
                <div>
                  <label className="field-label" htmlFor="mem-trigger">Trigger policy</label>
                  <select id="mem-trigger" className="select" value={triggerPolicy} onChange={(e) => setTriggerPolicy(e.target.value)}>
                    <option value="mention">mention (or DM)</option>
                    <option value="all">all messages</option>
                    <option value="none">none (record only)</option>
                  </select>
                </div>
                <div className="grid grid-cols-2 gap-3">
                  <div>
                    <label className="field-label" htmlFor="mem-reply">Reply</label>
                    <select id="mem-reply" className="select" value={replyPolicy} onChange={(e) => setReplyPolicy(e.target.value)}>
                      <option value="final_only">final only</option>
                      <option value="none">none</option>
                    </select>
                  </div>
                  <div>
                    <label className="field-label" htmlFor="mem-out">Outbound</label>
                    <select id="mem-out" className="select" value={outboundPolicy} onChange={(e) => setOutboundPolicy(e.target.value)}>
                      <option value="reply_only">reply only</option>
                      <option value="proactive">proactive</option>
                      <option value="none">none</option>
                    </select>
                  </div>
                </div>
              </div>
              <p className="mt-2.5 text-[11.5px] leading-relaxed text-muted">New memberships always start <b>paused</b>. Review the policies, then activate to authorise this conversation for the agent.</p>
              {(memErr || createMem.error) && <div className="mt-3"><ErrorNote error={memErr || createMem.error} /></div>}
              <div className="mt-3 flex items-center gap-2">
                <button className="btn btn-accent" disabled={createMem.isPending} onClick={submitMembership}>
                  {createMem.isPending ? <Spinner size={13} /> : <Plus size={13} />} Create paused membership
                </button>
                <button className="btn btn-ghost" onClick={() => setShowNewMem(false)}>Cancel</button>
              </div>
            </div>
          )}

          {membershipsQ.isLoading ? (
            <div className="flex items-center gap-2 py-6 text-muted"><Spinner /> Loading memberships…</div>
          ) : memberships.length === 0 ? (
            <div className="rounded-lg border border-dashed border-line-strong px-4 py-5 text-center text-[12.5px] text-muted">
              No conversation is authorised on this channel yet. Inbound messages are recorded as candidates only until you create and activate a membership.
            </div>
          ) : (
            <div className="space-y-2.5">
              {memberships.map((m) => (
                <div key={m.id} className={`gh-card-flat px-3.5 py-3 ${m.status === 'paused' ? 'opacity-85' : ''}`}>
                  <div className="flex items-start justify-between gap-3">
                    <div className="min-w-0">
                      <div className="flex flex-wrap items-center gap-2">
                        <StatusStamp status={m.status} />
                        <span className="font-display text-[18px] leading-tight text-ink">{m.display_name || m.external_conversation_id}</span>
                        <span className="tag">{m.conversation_kind}</span>
                        <span className="font-mono text-[10px] text-faint">v{m.version}</span>
                      </div>
                      <div className="mt-1.5 flex flex-wrap items-center gap-x-2 gap-y-1 text-[12px] text-muted">
                        <span className="mono text-ink-soft">{m.external_conversation_id}</span>
                        <span>·</span>
                        <Avatar name={m.agent_name} size={20} />
                        <Link to={`/agents/${m.agent_name}`} className="mono font-medium text-ink hover:text-accent">{m.agent_name}</Link>
                        <span className="font-mono text-[10.5px]">({policyLabel(m)} · trust {m.trust_domain})</span>
                      </div>
                    </div>
                    <div className="flex shrink-0 items-center gap-1">
                      <button className={`btn btn-sm ${m.status === 'paused' ? 'btn-accent' : ''}`} disabled={toggleMem.isPending} onClick={() => toggleMem.mutate({ id: m.id, status: m.status === 'paused' ? 'active' : 'paused' })}>
                        {m.status === 'paused' ? 'Activate' : 'Pause'}
                      </button>
                      <button className="btn btn-ghost btn-sm !px-2 text-accent-deep" title="Delete membership" disabled={delMem.isPending} onClick={() => { if (window.confirm(`Remove membership for ${m.display_name || m.external_conversation_id}?`)) delMem.mutate(m.id) }}>
                        <Trash2 size={13} />
                      </button>
                    </div>
                  </div>
                  {(m.purpose || m.role) && (
                    <div className="mt-2.5 grid gap-1.5 text-[12px] leading-relaxed text-ink-soft sm:grid-cols-2">
                      {m.purpose && <div><span className="eyebrow mr-1.5 !text-[9px]">purpose</span>{m.purpose}</div>}
                      {m.role && <div><span className="eyebrow mr-1.5 !text-[9px]">role</span>{m.role}</div>}
                      {m.guidance && <div className="sm:col-span-2"><span className="eyebrow mr-1.5 !text-[9px]">guidance</span>{m.guidance}</div>}
                    </div>
                  )}
                </div>
              ))}
            </div>
          )}

          {candidates.length > 0 && (
            <div className="mt-4 rounded-xl border border-amber/40 bg-amber/5 px-3.5 py-3">
              <div className="eyebrow mb-2 !text-amber">Discovered conversations · not authorised ({candidates.length})</div>
              <div className="space-y-1.5">
                {candidates.map((c) => (
                  <div key={c.id} className="flex flex-wrap items-center gap-2 text-[12.5px]">
                    <span className="mono font-medium text-ink">{c.external_conversation_id}</span>
                    {c.display_name && <span className="text-muted">“{c.display_name}”</span>}
                    <span className="tag">{c.conversation_kind}</span>
                    <span className="text-[11px] text-faint">seen {timeAgo(c.discovered_at)}</span>
                    <button className="btn btn-sm ml-auto" onClick={() => startMembershipFromCandidate(c)}>Configure membership</button>
                  </div>
                ))}
              </div>
              <p className="mt-2 text-[11.5px] leading-relaxed text-muted">Candidates prove someone spoke in a conversation; they never trigger an agent or grant reply rights.</p>
            </div>
          )}
        </section>

        {/* addresses */}
        <section className="gh-card px-5 py-5">
          <SectionTitle right={<span className="font-mono text-[10.5px] text-faint">for structured mentions</span>}>
            <span className="inline-flex items-center gap-1.5"><AtSign size={12} /> Agent addresses on this channel</span>
          </SectionTitle>
          {addresses.length === 0 ? (
            <div className="text-[12.5px] leading-relaxed text-muted">No addresses mapped. In Slack or Feishu, structured mentions match an agent's external id (e.g. bot user id / open_id); without an address, only the agent name matches.</div>
          ) : (
            <div className="space-y-1.5">
              {addresses.map((a) => (
                <div key={a.id} className="flex items-center gap-2.5 rounded-lg border border-line bg-card px-3 py-2">
                  <Avatar name={a.agent_name} size={24} />
                  <span className="mono text-[12px] font-semibold text-ink">{a.agent_name}</span>
                  <span className="text-muted">→</span>
                  <span className="mono text-[12px] text-ink-soft">{a.external_id}</span>
                  <button className="ml-auto rounded p-1 text-faint hover:text-accent-deep" title="Remove address" disabled={removeAddress.isPending} onClick={() => removeAddress.mutate(a.agent_name)}><X size={13} /></button>
                </div>
              ))}
            </div>
          )}
          <form className="mt-3 flex flex-wrap items-center gap-2" onSubmit={(e) => { e.preventDefault(); if (addrAgent && addrExt.trim()) addAddress.mutate() }}>
            <select className="select !w-[130px] !py-1.5 !text-[12px]" value={addrAgent} onChange={(e) => setAddrAgent(e.target.value)} aria-label="Address agent">
              <option value="">Agent…</option>
              {agents.map((a) => <option key={a.id} value={a.name}>{a.name}</option>)}
            </select>
            <input className="input !mono !min-w-[130px] !flex-1 !py-1.5 !text-[12px]" placeholder="external id (U_BOT / ou_…)" value={addrExt} onChange={(e) => setAddrExt(e.target.value)} />
            <button className="btn btn-sm" type="submit" disabled={!addrAgent || !addrExt.trim() || addAddress.isPending}><Plus size={12} /> Set</button>
          </form>
          {addrErr && <div className="mt-2"><ErrorNote error={addrErr} /></div>}
        </section>
      </div>

      <div className="min-w-0 space-y-5">
        {/* simulator */}
        {isMock && (
          <section className="gh-card px-5 py-5">
            <div className="mb-3 flex items-center justify-between">
              <div className="eyebrow flex items-center gap-2 !text-ink"><MessageSquare size={12} /> Simulate an inbound message</div>
              <span className="font-mono text-[10.5px] text-faint">offline mock channel</span>
            </div>
            {memberships.length === 0 && candidates.length === 0 ? (
              <div className="rounded-lg border border-dashed border-line-strong px-4 py-4 text-[12.5px] leading-relaxed text-muted">
                First send a message to an unknown conversation (it becomes a candidate), or create and activate a membership for a conversation id, then simulate messages here.
              </div>
            ) : null}
            <div className="grid gap-3 sm:grid-cols-2">
              <div>
                <label className="field-label" htmlFor="sim-conv">Conversation</label>
                {memberships.length > 0 ? (
                  <select id="sim-conv" className="select" value={simConv} onChange={(e) => { setSimConv(e.target.value); setSimMentions([]) }}>
                    <option value="">Select…</option>
                    {memberships.map((m) => (
                      <option key={m.id} value={m.external_conversation_id}>{m.display_name || m.external_conversation_id} ({m.status})</option>
                    ))}
                  </select>
                ) : (
                  <input id="sim-conv" className="input mono !text-[12.5px]" placeholder="e.g. C_OPS" value={simConv} onChange={(e) => setSimConv(e.target.value)} />
                )}
                {memberships.length > 0 && (
                  <input className="input mono mt-1.5 !py-1.5 !text-[11.5px]" placeholder="or type a new conversation id" value={simConv} onChange={(e) => setSimConv(e.target.value)} />
                )}
              </div>
              <div>
                <label className="field-label" htmlFor="sim-sender">Sender name</label>
                <input id="sim-sender" className="input" value={simSender} onChange={(e) => setSimSender(e.target.value)} />
              </div>
            </div>
            <div className="mt-3">
              <div className="field-label">Structured mentions</div>
              <div className="flex flex-wrap gap-1.5">
                {agents.map((a) => {
                  const on = simMentions.includes(a.name)
                  return (
                    <button key={a.id} type="button" className={`btn btn-sm ${on ? 'btn-ink' : ''}`} onClick={() => setSimMentions((prev) => (on ? prev.filter((x) => x !== a.name) : [...prev, a.name]))}>
                      @{a.name}
                    </button>
                  )
                })}
              </div>
            </div>
            <div className="mt-3">
              <label className="field-label" htmlFor="sim-body">Message body (untrusted external text)</label>
              <textarea id="sim-body" className="textarea" rows={3} placeholder="Ask the agent something, or test a prompt injection…" value={simBody} onChange={(e) => setSimBody(e.target.value)} />
            </div>
            {simErr && <div className="mt-2"><ErrorNote error={simErr} /></div>}
            {simResult && <div className="mt-2 rounded-lg border border-green/40 bg-green/5 px-3 py-2 font-mono text-[11.5px] text-ink-soft">{simResult}</div>}
            <button className="btn btn-accent mt-3" disabled={simulate.isPending} onClick={submitSim}>
              {simulate.isPending ? <Spinner size={13} /> : <Send size={13} />} Send simulated inbound
            </button>
            <p className="mt-2 text-[11.5px] leading-relaxed text-muted">Ignored if the conversation has no active membership or the mention/trigger policy doesn't match. Queued messages become normal root runs; the agent's final answer returns through the outbox (reply policy permitting).</p>
          </section>
        )}

        {/* inbox */}
        <section className="gh-card px-5 py-5">
          <SectionTitle right={<span className="font-mono text-[10.5px] text-faint">{inbox.length} recent</span>}>
            <span className="inline-flex items-center gap-1.5"><Hash size={12} /> Inbox</span>
          </SectionTitle>
          {inboxQ.isLoading ? (
            <div className="flex items-center gap-2 py-5 text-muted"><Spinner /> Loading inbox…</div>
          ) : inbox.length === 0 ? (
            <div className="rounded-lg border border-dashed border-line-strong px-4 py-4 text-center text-[12.5px] text-muted">No inbound events yet.</div>
          ) : (
            <div className="scroll-thin max-h-[300px] space-y-2 overflow-y-auto pr-1">
              {inbox.map((r) => (
                <div key={r.id} className="gh-card-flat px-3 py-2.5">
                  <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
                    <StatusStamp status={r.status} />
                    <span className="mono text-[11.5px] font-medium text-ink">{r.external_conversation_id}</span>
                    <span className="text-[12px] text-muted">{r.sender_name || r.sender_id || 'unknown'}</span>
                    <span className="ml-auto font-mono text-[10px] text-faint" title={fmtTime(r.received_at)}>{timeAgo(r.received_at)}</span>
                  </div>
                  <div className="mt-1.5 line-clamp-2 text-[12.5px] leading-snug text-ink-soft">{r.body}</div>
                  <div className="mt-1 flex flex-wrap items-center gap-2 font-mono text-[10px] text-faint">
                    <span>{r.external_message_id}</span>
                    {r.mentions.length > 0 && <span>mentions: {r.mentions.join(', ')}</span>}
                    {r.run_id && <Link to={`/runs/${r.run_id}`} className="gh-link !text-[10.5px]">run {shortId(r.run_id)} →</Link>}
                  </div>
                </div>
              ))}
            </div>
          )}
        </section>

        {/* outbox */}
        <section className="gh-card px-5 py-5">
          <SectionTitle right={<span className="font-mono text-[10.5px] text-faint">{outbox.length} recent</span>}>
            <span className="inline-flex items-center gap-1.5"><Send size={12} /> Outbox</span>
          </SectionTitle>
          {outboxQ.isLoading ? (
            <div className="flex items-center gap-2 py-5 text-muted"><Spinner /> Loading outbox…</div>
          ) : outbox.length === 0 ? (
            <div className="rounded-lg border border-dashed border-line-strong px-4 py-4 text-center text-[12.5px] text-muted">No outbound messages yet. Final answers from channel-triggered runs appear here when the reply policy allows.</div>
          ) : (
            <div className="scroll-thin max-h-[320px] space-y-2 overflow-y-auto pr-1">
              {outbox.map((o) => (
                <div key={o.id} className="gh-card-flat px-3 py-2.5">
                  <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
                    <StatusStamp status={o.status} />
                    <span className="mono text-[11.5px] font-medium text-ink">{o.external_conversation_id}</span>
                    <span className="font-mono text-[10px] text-muted">attempts {o.attempts}</span>
                    <span className="ml-auto font-mono text-[10px] text-faint" title={fmtTime(o.sent_at || o.created_at)}>{timeAgo(o.sent_at || o.created_at)}</span>
                  </div>
                  <div className="mt-1.5 line-clamp-3 whitespace-pre-wrap text-[12.5px] leading-snug text-ink-soft">{o.body}</div>
                  {o.last_error && <div className="mt-1.5 rounded border border-accent/35 bg-accent/5 px-2 py-1 font-mono text-[10.5px] text-accent-deep">{o.last_error}</div>}
                  <div className="mt-1.5 flex flex-wrap items-center gap-2 font-mono text-[10px] text-faint">
                    {o.external_message_id && <span>sent as {o.external_message_id}</span>}
                    {o.run_id && <Link to={`/runs/${o.run_id}`} className="gh-link !text-[10.5px]">run {shortId(o.run_id)} →</Link>}
                    {o.status === 'failed' && (
                      <button className="btn btn-sm ml-auto" disabled={retryOutbox.isPending} onClick={() => retryOutbox.mutate(o.id)}>
                        <RefreshCw size={11} /> Retry
                      </button>
                    )}
                  </div>
                </div>
              ))}
            </div>
          )}
          <p className="mt-3 text-[11.5px] leading-relaxed text-muted">Outbox delivery is at-least-once with a 60 s lease, 3 attempts with backoff and manual retry. Replies are threaded to the original external message when the provider supports it.</p>
        </section>
      </div>
    </div>
  )
}

export default function Channels() {
  const qc = useQueryClient()
  const channelsQ = useQuery({ queryKey: ['channels'], queryFn: () => get<{ channels: ChannelInfo[] }>('/api/v1/channels'), refetchInterval: 5000 })
  const agentsQ = useQuery({ queryKey: ['agents'], queryFn: () => get<{ agents: Agent[] }>('/api/v1/agents') })
  const channels = channelsQ.data?.channels || []
  const agents = agentsQ.data?.agents || []

  const [selectedId, setSelectedId] = useState('')
  const selected = channels.find((c) => c.id === selectedId) || channels[0]

  const [showNew, setShowNew] = useState(false)
  const [name, setName] = useState('')
  const [provider, setProvider] = useState<ChannelProvider>('mock')
  const [sendUrl, setSendUrl] = useState('')
  const [apiBase, setApiBase] = useState('')
  const [envA, setEnvA] = useState('')
  const [envB, setEnvB] = useState('')
  const [envC, setEnvC] = useState('')
  const [err, setErr] = useState('')

  const invalidate = () => {
    qc.invalidateQueries({ queryKey: ['channels'] })
    qc.invalidateQueries({ queryKey: ['audit'] })
  }
  const create = useMutation({
    mutationFn: () => {
      let config: Record<string, any> = {}
      if (provider === 'webhook') config = { send_url: sendUrl.trim(), ...(envA.trim() ? { secret_env: envA.trim() } : {}) }
      if (provider === 'slack') config = { ...(envA.trim() ? { signing_secret_env: envA.trim() } : {}), ...(envB.trim() ? { bot_token_env: envB.trim() } : {}), ...(apiBase.trim() ? { api_base: apiBase.trim() } : {}) }
      if (provider === 'feishu') config = { ...(envA.trim() ? { verification_token_env: envA.trim() } : {}), ...(envB.trim() ? { app_id_env: envB.trim() } : {}), ...(envC.trim() ? { app_secret_env: envC.trim() } : {}), ...(apiBase.trim() ? { api_base: apiBase.trim() } : {}) }
      return post<ChannelInfo>('/api/v1/channels', { name: name.trim(), provider, config })
    },
    onSuccess: (ch) => {
      setSelectedId(ch.id)
      setShowNew(false)
      setName(''); setSendUrl(''); setApiBase(''); setEnvA(''); setEnvB(''); setEnvC(''); setErr('')
      invalidate()
    },
  })
  const toggleChannel = useMutation({
    mutationFn: (ch: ChannelInfo) => patch(`/api/v1/channels/${ch.id}`, { status: ch.status === 'active' ? 'disabled' : 'active' }),
    onSuccess: invalidate,
  })
  const deleteChannel = useMutation({ mutationFn: (id: string) => api(`/api/v1/channels/${id}`, { method: 'DELETE' }), onSuccess: () => { setSelectedId(''); invalidate() } })

  const submit = () => {
    if (name.trim().length < 2) {
      setErr('Channel name must be at least 2 characters.')
      return
    }
    if (provider === 'webhook' && !/^https?:\/\//.test(sendUrl.trim())) {
      setErr('Webhook bridge channels need a send_url (http/https).')
      return
    }
    setErr('')
    create.mutate()
  }

  return (
    <div>
      <PageHeader
        eyebrow="Channels"
        title={
          <>
            Governed conversations, <span className="display-italic text-accent">not open inboxes.</span>
          </>
        }
        lede="Bring external conversations into the office behind explicit memberships: an agent, a purpose, a role, trigger/reply/outbound policies and a trust domain. New memberships start paused; only final answers are delivered, and only when policy allows."
        actions={
          <button className={`btn ${showNew ? '' : 'btn-accent'}`} onClick={() => { setShowNew((v) => !v); setErr(''); create.reset() }}>
            {showNew ? <X size={15} /> : <Plus size={15} />} {showNew ? 'Close' : 'New channel'}
          </button>
        }
      />

      {showNew && (
        <section className="gh-card fade-up mb-5 px-5 py-5">
          <div className="mb-4">
            <div className="eyebrow mb-1">Connect an external surface</div>
            <h2 className="font-display text-[22px] text-ink">New channel</h2>
            <p className="mt-1 text-[12.5px] leading-relaxed text-muted">Secrets are never stored here: config only names environment variables that the server reads at delivery time (see docs/channels.md). Start with the offline mock simulator to try the full round-trip.</p>
          </div>
          <div className="grid gap-3 sm:grid-cols-2">
            <div>
              <label className="field-label" htmlFor="chn-name">Name</label>
              <input id="chn-name" className="input" placeholder="e.g. Support room" value={name} onChange={(e) => setName(e.target.value)} />
            </div>
            <div>
              <label className="field-label" htmlFor="chn-provider">Provider</label>
              <select id="chn-provider" className="select" value={provider} onChange={(e) => setProvider(e.target.value as ChannelProvider)}>
                {PROVIDERS.map((p) => <option key={p.value} value={p.value}>{p.label}</option>)}
              </select>
              <p className="mt-1 text-[11.5px] text-muted">{PROVIDERS.find((p) => p.value === provider)?.blurb}</p>
            </div>
            {provider === 'webhook' && (
              <>
                <div>
                  <label className="field-label" htmlFor="chn-send">Send URL</label>
                  <input id="chn-send" className="input mono !text-[12px]" placeholder="https://bridge.example/send" value={sendUrl} onChange={(e) => setSendUrl(e.target.value)} />
                </div>
                <div>
                  <label className="field-label" htmlFor="chn-enva">Secret env var</label>
                  <input id="chn-enva" className="input mono !text-[12px]" placeholder="GUILDHOUSE_WEBHOOK_SECRET" value={envA} onChange={(e) => setEnvA(e.target.value)} />
                </div>
              </>
            )}
            {provider === 'slack' && (
              <>
                <div>
                  <label className="field-label" htmlFor="chn-enva">Signing secret env var</label>
                  <input id="chn-enva" className="input mono !text-[12px]" placeholder="SLACK_SIGNING_SECRET" value={envA} onChange={(e) => setEnvA(e.target.value)} />
                </div>
                <div>
                  <label className="field-label" htmlFor="chn-envb">Bot token env var</label>
                  <input id="chn-envb" className="input mono !text-[12px]" placeholder="SLACK_BOT_TOKEN" value={envB} onChange={(e) => setEnvB(e.target.value)} />
                </div>
                <div>
                  <label className="field-label" htmlFor="chn-api">API base (optional)</label>
                  <input id="chn-api" className="input mono !text-[12px]" placeholder="https://slack.com/api" value={apiBase} onChange={(e) => setApiBase(e.target.value)} />
                </div>
              </>
            )}
            {provider === 'feishu' && (
              <>
                <div>
                  <label className="field-label" htmlFor="chn-enva">Verification token env var</label>
                  <input id="chn-enva" className="input mono !text-[12px]" placeholder="FEISHU_VERIFICATION_TOKEN" value={envA} onChange={(e) => setEnvA(e.target.value)} />
                </div>
                <div>
                  <label className="field-label" htmlFor="chn-envb">App id env var</label>
                  <input id="chn-envb" className="input mono !text-[12px]" placeholder="FEISHU_APP_ID" value={envB} onChange={(e) => setEnvB(e.target.value)} />
                </div>
                <div>
                  <label className="field-label" htmlFor="chn-envc">App secret env var</label>
                  <input id="chn-envc" className="input mono !text-[12px]" placeholder="FEISHU_APP_SECRET" value={envC} onChange={(e) => setEnvC(e.target.value)} />
                </div>
                <div>
                  <label className="field-label" htmlFor="chn-api">API base (optional)</label>
                  <input id="chn-api" className="input mono !text-[12px]" placeholder="https://open.feishu.cn" value={apiBase} onChange={(e) => setApiBase(e.target.value)} />
                </div>
              </>
            )}
          </div>
          {(err || create.error) && <div className="mt-3"><ErrorNote error={err || create.error} /></div>}
          <div className="mt-4 flex items-center gap-2">
            <button className="btn btn-accent" disabled={create.isPending} onClick={submit}>{create.isPending ? <Spinner size={13} /> : <Plus size={13} />} Create channel</button>
            <button className="btn btn-ghost" onClick={() => setShowNew(false)}>Cancel</button>
          </div>
        </section>
      )}

      {channelsQ.isLoading ? (
        <div className="flex items-center gap-2 py-10 text-muted"><Spinner /> Loading channels…</div>
      ) : channelsQ.error ? (
        <ErrorNote error={channelsQ.error} />
      ) : channels.length === 0 ? (
        <EmptyState icon={<MessageSquare size={26} />} title="No channels connected" body="Create a mock channel to try the governed inbound → agent → outbound loop offline, or connect Slack, Feishu or a signed webhook bridge." action={<button className="btn btn-accent" onClick={() => setShowNew(true)}><Plus size={14} /> New channel</button>} />
      ) : (
        <>
          <div className="mb-5 flex flex-wrap gap-2">
            {channels.map((c) => {
              const active = selected?.id === c.id
              return (
                <button key={c.id} onClick={() => setSelectedId(c.id)} className={`gh-card-soft px-4 py-3 text-left transition ${active ? '!border-ink shadow-[3px_3px_0_0_rgba(24,21,17,0.9)]' : 'hover:-translate-y-0.5'}`}>
                  <div className="flex items-center gap-2">
                    <span className="font-display text-[17px] leading-none text-ink">{c.name}</span>
                    <span className="tag">{c.provider}</span>
                    {c.status === 'disabled' && <StatusStamp status="paused" label="Disabled" />}
                  </div>
                  <div className="mt-1.5 font-mono text-[10.5px] text-muted">{c.active_membership_count}/{c.membership_count} memberships active</div>
                </button>
              )
            })}
          </div>
          {selected && (
            <div key={selected.id}>
              <div className="mb-4 flex flex-wrap items-center gap-2 rounded-xl border border-ink/15 bg-card/70 px-4 py-3">
                <span className="font-mono text-[11px] text-muted">Events endpoint</span>
                <span className="mono text-[11.5px] text-ink">{selected.events_path}</span>
                <CopyButton text={window.location.origin + selected.events_path} label="Copy URL" />
                {selected.provider !== 'mock' && <span className="tag !border-amber/50 !text-amber">signature/token verified by provider adapter</span>}
                <div className="ml-auto flex items-center gap-1.5">
                  <button className="btn btn-sm" disabled={toggleChannel.isPending} onClick={() => toggleChannel.mutate(selected)}>{selected.status === 'active' ? 'Disable channel' : 'Enable channel'}</button>
                  <button className="btn btn-ghost btn-sm !px-2 text-accent-deep" title="Delete channel" disabled={deleteChannel.isPending} onClick={() => { if (window.confirm(`Delete channel "${selected.name}" and its memberships/inbox/outbox metadata?`)) deleteChannel.mutate(selected.id) }}>
                    <Trash2 size={13} />
                  </button>
                </div>
              </div>
              {selected.status === 'disabled' && <div className="mb-4 rounded-lg border border-amber/50 bg-amber/8 px-4 py-2.5 text-[13px] text-ink-soft">Channel disabled: provider events are rejected and outbox deliveries fail until re-enabled.</div>}
              <Workspace key={selected.id} channel={selected} agents={agents} />
            </div>
          )}
        </>
      )}
    </div>
  )
}
