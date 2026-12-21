import { useMemo, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Link } from 'react-router-dom'
import { ArrowRight, Network, Plus, Trash2, UserPlus, UsersRound, X } from 'lucide-react'
import { api, get, post } from '../api'
import type { Agent, TeamData, TeamGroup } from '../types'
import OrgMap from '../components/OrgMap'
import {
  Avatar,
  EmptyState,
  ErrorNote,
  PageHeader,
  SectionTitle,
  Spinner,
  timeAgo,
} from '../components/ui'

function GroupCard({ group, agents }: { group: TeamGroup; agents: Agent[] }) {
  const qc = useQueryClient()
  const [agentName, setAgentName] = useState('')
  const [responsibility, setResponsibility] = useState('')
  const invalidate = () => {
    qc.invalidateQueries({ queryKey: ['team'] })
    qc.invalidateQueries({ queryKey: ['audit'] })
  }
  const addMember = useMutation({
    mutationFn: () => post(`/api/v1/team/groups/${group.id}/members`, { agent: agentName, responsibility }),
    onSuccess: () => {
      setAgentName('')
      setResponsibility('')
      invalidate()
    },
  })
  const removeMember = useMutation({
    mutationFn: (name: string) => api(`/api/v1/team/groups/${group.id}/members/${name}`, { method: 'DELETE' }),
    onSuccess: invalidate,
  })
  const removeGroup = useMutation({
    mutationFn: () => api(`/api/v1/team/groups/${group.id}`, { method: 'DELETE' }),
    onSuccess: invalidate,
  })
  const candidates = agents.filter((a) => !group.members.some((m) => m.agent_id === a.id))

  return (
    <div className="gh-card-flat px-4 py-3.5">
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0">
          <div className="flex items-center gap-2">
            <UsersRound size={15} className="text-accent" />
            <h3 className="font-display text-[19px] leading-tight text-ink">{group.name}</h3>
          </div>
          {group.purpose && <p className="mt-1 text-[12.5px] leading-relaxed text-muted">{group.purpose}</p>}
        </div>
        <button
          className="btn btn-ghost btn-sm !px-2 text-accent-deep"
          title="Delete group"
          disabled={removeGroup.isPending}
          onClick={() => {
            if (window.confirm(`Delete collaboration group "${group.name}"? Reporting lines are unaffected.`)) removeGroup.mutate()
          }}
        >
          <Trash2 size={13} />
        </button>
      </div>

      <div className="mt-3 space-y-1.5">
        {group.members.length === 0 && <div className="text-[12px] text-muted">No members yet. Add agents who work together without a reporting line.</div>}
        {group.members.map((m) => (
          <div key={m.agent_id} className="flex items-center gap-2.5 rounded-lg border border-line bg-card px-2.5 py-2">
            <Avatar name={m.name} size={24} title={m.title} />
            <div className="min-w-0 flex-1">
              <Link to={`/agents/${m.name}`} className="mono text-[12px] font-semibold text-ink hover:text-accent">
                {m.name}
              </Link>
              <span className="ml-2 text-[12px] text-muted">{m.responsibility || 'member'}</span>
            </div>
            <button className="rounded p-1 text-faint transition hover:bg-accent/10 hover:text-accent-deep" title="Remove member" disabled={removeMember.isPending} onClick={() => removeMember.mutate(m.name)}>
              <X size={13} />
            </button>
          </div>
        ))}
      </div>

      <form
        className="mt-3 flex flex-wrap items-center gap-2"
        onSubmit={(e) => {
          e.preventDefault()
          if (agentName) addMember.mutate()
        }}
      >
        <select className="select !w-[130px] !py-1.5 !text-[12px]" value={agentName} onChange={(e) => setAgentName(e.target.value)} aria-label={`Add member to ${group.name}`}>
          <option value="">Add agent…</option>
          {candidates.map((a) => (
            <option key={a.id} value={a.name}>
              {a.name}
            </option>
          ))}
        </select>
        <input
          className="input !min-w-[120px] !flex-1 !py-1.5 !text-[12px]"
          placeholder="responsibility (optional)"
          value={responsibility}
          onChange={(e) => setResponsibility(e.target.value)}
        />
        <button className="btn btn-sm" type="submit" disabled={!agentName || addMember.isPending}>
          <UserPlus size={12} /> Add
        </button>
      </form>
      {addMember.error && <div className="mt-2"><ErrorNote error={addMember.error} /></div>}
      {removeGroup.error && <div className="mt-2"><ErrorNote error={removeGroup.error} /></div>}
    </div>
  )
}

export default function Team() {
  const qc = useQueryClient()
  const q = useQuery({ queryKey: ['team'], queryFn: () => get<TeamData>('/api/v1/team'), refetchInterval: 5000 })
  const agentsQ = useQuery({ queryKey: ['agents'], queryFn: () => get<{ agents: Agent[] }>('/api/v1/agents') })
  const [parent, setParent] = useState('')
  const [child, setChild] = useState('')
  const [groupName, setGroupName] = useState('')
  const [groupPurpose, setGroupPurpose] = useState('')

  const invalidate = () => {
    qc.invalidateQueries({ queryKey: ['team'] })
    qc.invalidateQueries({ queryKey: ['org'] })
    qc.invalidateQueries({ queryKey: ['overview'] })
  }
  const addRelation = useMutation({
    mutationFn: () => post('/api/v1/team/relations', { parent, child }),
    onSuccess: () => {
      setParent('')
      setChild('')
      invalidate()
    },
  })
  const removeRelation = useMutation({
    mutationFn: (id: string) => api(`/api/v1/team/relations/${id}`, { method: 'DELETE' }),
    onSuccess: invalidate,
  })
  const createGroup = useMutation({
    mutationFn: () => post('/api/v1/team/groups', { name: groupName, purpose: groupPurpose }),
    onSuccess: () => {
      setGroupName('')
      setGroupPurpose('')
      invalidate()
    },
  })

  const agents = agentsQ.data?.agents || []
  const team = q.data
  const byManager = useMemo(() => {
    const map = new Map<string, { name: string; title: string; reports: TeamData['relations'] }>()
    for (const r of team?.relations || []) {
      const cur = map.get(r.parent_agent_id) || { name: r.parent_name, title: r.parent_title, reports: [] }
      cur.reports.push(r)
      map.set(r.parent_agent_id, cur)
    }
    return [...map.entries()]
  }, [team?.relations])
  const managedIds = new Set((team?.relations || []).map((r) => r.child_agent_id))
  const topLevel = agents.filter((a) => !managedIds.has(a.id))

  if (q.isLoading) {
    return (
      <div className="flex items-center gap-2 py-16 text-muted">
        <Spinner /> Reading the org chart…
      </div>
    )
  }
  if (q.error || !team) return <ErrorNote error={q.error || 'Failed to load team'} />

  return (
    <div>
      <PageHeader
        eyebrow="Team"
        title={
          <>
            Reporting lines, <span className="display-italic text-accent">working groups,</span> and delegated authority.
          </>
        }
        lede="Reporting lines and groups describe how humans and agents are organised. They are governance views — what an agent may actually delegate is still governed by its charter and enforced by the runtime."
      />

      <div className="grid gap-5 xl:grid-cols-[1.05fr_0.95fr]">
        <div className="min-w-0 space-y-5">
          <section className="gh-card px-5 py-5">
            <SectionTitle right={<span className="font-mono text-[10.5px] text-faint">one manager per agent · no cycles</span>}>
              <span className="inline-flex items-center gap-1.5"><Network size={12} /> Reporting lines</span>
            </SectionTitle>
            {byManager.length === 0 ? (
              <EmptyState title="No reporting lines yet" body="Connect a manager to an agent. Each agent reports to at most one manager." />
            ) : (
              <div className="space-y-3">
                {byManager.map(([managerId, info]) => (
                  <div key={managerId} className="gh-card-flat px-3.5 py-3">
                    <div className="flex items-center gap-2.5">
                      <Avatar name={info.name} size={28} title={info.title} />
                      <div className="min-w-0">
                        <Link to={`/agents/${info.name}`} className="mono text-[12.5px] font-semibold text-ink hover:text-accent">
                          {info.name}
                        </Link>
                        <span className="ml-2 text-[12px] text-muted">{info.title}</span>
                      </div>
                      <span className="ml-auto font-mono text-[10px] uppercase tracking-wider text-faint">manages {info.reports.length}</span>
                    </div>
                    <div className="mt-2.5 space-y-1.5 border-l border-dashed border-line-strong pl-4">
                      {info.reports.map((r) => (
                        <div key={r.id} className="flex items-center gap-2">
                          <Avatar name={r.child_name} size={22} title={r.child_title} />
                          <Link to={`/agents/${r.child_name}`} className="mono text-[12px] text-ink hover:text-accent">
                            {r.child_name}
                          </Link>
                          <span className="truncate text-[11.5px] text-muted">{r.child_title}</span>
                          <button
                            className="ml-auto rounded p-1 text-faint transition hover:bg-accent/10 hover:text-accent-deep"
                            title="Remove reporting line"
                            disabled={removeRelation.isPending}
                            onClick={() => removeRelation.mutate(r.id)}
                          >
                            <X size={13} />
                          </button>
                        </div>
                      ))}
                    </div>
                  </div>
                ))}
              </div>
            )}
            <form
              className="mt-4 flex flex-wrap items-end gap-2 border-t border-line pt-4"
              onSubmit={(e) => {
                e.preventDefault()
                if (parent && child && parent !== child) addRelation.mutate()
              }}
            >
              <div>
                <label className="field-label" htmlFor="rel-parent">Manager</label>
                <select id="rel-parent" className="select !w-[150px] !py-1.5 !text-[12.5px]" value={parent} onChange={(e) => setParent(e.target.value)}>
                  <option value="">Select…</option>
                  {agents.map((a) => (
                    <option key={a.id} value={a.name}>{a.name}</option>
                  ))}
                </select>
              </div>
              <ArrowRight size={14} className="mb-2 text-faint" />
              <div>
                <label className="field-label" htmlFor="rel-child">Reports to them</label>
                <select id="rel-child" className="select !w-[150px] !py-1.5 !text-[12.5px]" value={child} onChange={(e) => setChild(e.target.value)}>
                  <option value="">Select…</option>
                  {agents.filter((a) => a.name !== parent).map((a) => (
                    <option key={a.id} value={a.name}>{a.name}</option>
                  ))}
                </select>
              </div>
              <button className="btn btn-sm ml-auto" type="submit" disabled={!parent || !child || addRelation.isPending}>
                <Plus size={12} /> Add line
              </button>
            </form>
            {addRelation.error && <div className="mt-2"><ErrorNote error={addRelation.error} /></div>}
            {topLevel.length > 0 && (
              <div className="mt-4 border-t border-line pt-3">
                <div className="eyebrow mb-2">No manager</div>
                <div className="flex flex-wrap gap-1.5">
                  {topLevel.map((a) => (
                    <Link key={a.id} to={`/agents/${a.name}`} className="tag hover:!border-ink">
                      {a.name}
                    </Link>
                  ))}
                </div>
              </div>
            )}
          </section>

          <section className="gh-card px-5 py-5">
            <SectionTitle right={<Link to="/agents" className="gh-link text-[12px]">Open roster →</Link>}>Delegation map</SectionTitle>
            <OrgMap graph={team.org} />
            <p className="mt-3 text-[12px] leading-relaxed text-muted">
              Arrow edges show which agents a manager's <em>charter</em> allows it to delegate work to. Reporting lines are recorded separately and never grant delegation power by themselves.
            </p>
          </section>
        </div>

        <div className="min-w-0 space-y-5">
          <section className="gh-card px-5 py-5">
            <SectionTitle right={<span className="font-mono text-[10.5px] text-faint">{team.groups.length} group{team.groups.length === 1 ? '' : 's'}</span>}>
              <span className="inline-flex items-center gap-1.5"><UsersRound size={12} /> Collaboration groups</span>
            </SectionTitle>
            {team.groups.length === 0 ? (
              <div className="rounded-lg border border-dashed border-line-strong px-4 py-5 text-center text-[12.5px] text-muted">
                No groups yet. Groups describe cross-functional crews (e.g. a release crew) without implying a manager.
              </div>
            ) : (
              <div className="space-y-3">
                {team.groups.map((g) => (
                  <GroupCard key={g.id} group={g} agents={agents} />
                ))}
              </div>
            )}
            <form
              className="mt-4 space-y-2 border-t border-line pt-4"
              onSubmit={(e) => {
                e.preventDefault()
                if (groupName.trim().length >= 2) createGroup.mutate()
              }}
            >
              <div className="grid gap-2 sm:grid-cols-2">
                <div>
                  <label className="field-label" htmlFor="grp-name">New group</label>
                  <input id="grp-name" className="input !py-1.5 !text-[12.5px]" placeholder="e.g. release-crew" value={groupName} onChange={(e) => setGroupName(e.target.value)} />
                </div>
                <div>
                  <label className="field-label" htmlFor="grp-purpose">Purpose</label>
                  <input id="grp-purpose" className="input !py-1.5 !text-[12.5px]" placeholder="what this crew is for" value={groupPurpose} onChange={(e) => setGroupPurpose(e.target.value)} />
                </div>
              </div>
              <button className="btn btn-sm" type="submit" disabled={groupName.trim().length < 2 || createGroup.isPending}>
                <Plus size={12} /> Create group
              </button>
            </form>
            {createGroup.error && <div className="mt-2"><ErrorNote error={createGroup.error} /></div>}
          </section>

          <section className="gh-card-flat px-4 py-3.5 text-[12.5px] leading-relaxed text-muted">
            <span className="eyebrow mb-1 block">Governance note</span>
            Reporting lines, groups and delegation authority are recorded separately. Changes here are audited as{' '}
            <span className="mono">org.*</span> and <span className="mono">group.*</span> entries; only the charter and the
            runtime's policy checks can authorise work.
          </section>
        </div>
      </div>
    </div>
  )
}
