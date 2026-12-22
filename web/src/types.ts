export type RunStatus =
  | 'queued'
  | 'running'
  | 'waiting_approval'
  | 'waiting_children'
  | 'completed'
  | 'partial'
  | 'failed'
  | 'cancelled'

export const TERMINAL: RunStatus[] = ['completed', 'partial', 'failed', 'cancelled']

export interface DelegatePolicy {
  roles: string[]
  max_parallel: number
  max_depth: number
  max_dispatches: number
}

export interface MessagingPolicy {
  allow: string[]
  max_hops: number
  max_chain_messages: number
  inbound_budget_usd: number
}

export interface BudgetPolicy {
  max_turns: number
  max_cost_usd: number
  max_wall_s: number
  max_output_tokens: number
}

export interface Charter {
  id: string
  agent_id: string
  version: number
  identity: string
  domain: string
  scope: string
  instructions: string
  model: string
  tools: string[]
  delegates: DelegatePolicy
  messaging: MessagingPolicy
  budget: BudgetPolicy
  created_at: string
}

export interface AgentStats {
  runs_total: number
  runs_active: number
  spend_usd: number
  pending_approvals: number
}

export interface Agent {
  id: string
  name: string
  title: string
  status: 'active' | 'paused'
  created_at: string
  updated_at: string
  charter: Charter
  version: number
  stats: AgentStats
}

export interface Message {
  id: string
  agent_id: string
  sender_kind: 'human' | 'agent' | 'system'
  sender_agent_id: string | null
  reply_to: string | null
  subject: string
  body: string
  status: string
  run_id: string | null
  created_at: string
  delivered_at: string | null
  answered_at: string | null
}

export interface RunSummary {
  id: string
  session_id: string
  agent_id: string
  charter_id: string
  parent_run_id: string | null
  parent_tool_call_id: string | null
  depth: number
  kind: 'root' | 'delegation'
  status: RunStatus
  termination_reason: string | null
  goal: string
  brief: Record<string, unknown>
  scope_paths: string[]
  tools: string[]
  attempt: number
  summary: string | null
  error: string | null
  flags: Flag[]
  cost_usd: number
  reserved_usd: number
  turns: number
  active_ms: number
  message_id: string | null
  reply_message_id: string | null
  created_at: string
  started_at: string | null
  ended_at: string | null
  updated_at: string
  agent_name?: string
  agent_title?: string
  session_title?: string
  charter_version?: number
}

export interface AgentDetail extends Agent {
  charters: Charter[]
  recent_runs: RunSummary[]
  recent_messages: Message[]
}

export interface Flag {
  pattern: string
  excerpt: string
  source?: string
}

export interface RunEvent {
  id?: number
  session_id: string
  session_seq: number
  run_id: string | null
  run_seq: number
  type: string
  payload: Record<string, any>
  ts: string
}

export interface ApprovalRequest {
  tool?: string
  path?: string
  summary?: string
  reason?: string
}

export interface Approval {
  id: string
  session_id: string
  run_id: string
  root_run_id: string
  tool_call_id: string
  tool_name: string
  args_hash: string
  request: ApprovalRequest
  status: 'pending' | 'approved' | 'denied' | 'expired' | 'cancelled'
  decision_reason: string | null
  decided_by: string | null
  created_at: string
  decided_at: string | null
  agent_id?: string
  agent_name?: string
  agent_title?: string
  run_status?: RunStatus
  run_goal?: string
  session_title?: string
  parent_run_id?: string | null
  depth?: number
}

export interface ArtifactMeta {
  id: string
  session_id?: string
  run_id?: string
  agent_id?: string
  name: string
  mime: string
  sha256: string
  size_bytes: number
  created_at?: string
}

export interface ArtifactDetail extends ArtifactMeta {
  content: string | null
}

export interface Evidence {
  id: number
  run_id: string
  session_id: string
  path: string
  line_start: number | null
  line_end: number | null
  excerpt: string
  excerpt_sha256: string
  source_tool: string
  created_at: string
}

export interface BudgetTree {
  cap_usd: number
  spent_usd: number
  reserved_usd: number
  stop_flag: boolean
  stop_reason: string | null
}

export interface SessionInfo {
  id: string
  title: string
  root_agent_id: string
  root_agent_name: string
  root_run_id: string | null
  budget_cap_usd: number
  max_depth: number
  status: 'active' | 'completed' | 'failed' | 'cancelled'
  last_seq: number
  created_at: string
  updated_at: string
  budget: BudgetTree
}

export interface UsageRow {
  key?: string
  label?: string
  session_id?: string
  run_id?: string
  agent_id?: string
  llm_call_id?: string
  provider?: string
  model?: string
  prompt_tokens: number
  completion_tokens: number
  cache_read_tokens: number
  cost_usd: number
  calls?: number
  source?: string
  created_at?: string
}

export interface RunDetail {
  run: RunSummary
  session: SessionInfo
  tree: RunSummary[]
  events: RunEvent[]
  events_truncated?: boolean
  events_total?: number
  approvals: Approval[]
  artifacts: ArtifactMeta[]
  evidence: Evidence[]
  usage: UsageRow[]
}

export interface AuditEntry {
  seq: number
  ts: string
  actor: string
  action: string
  subject_type: string
  subject_id: string
  session_id: string | null
  data: Record<string, unknown>
  prev_hash: string
  hash: string
}

export interface ChainInfo {
  ok: boolean
  checked: number
  head_hash?: string
  error?: string
  broken_seq?: number
}

export interface SearchHit {
  kind: string
  ref_id: string
  agent_id: string
  agent_name: string
  agent_title: string
  session_id: string | null
  title: string
  snippet: string
}

export interface OrgNode {
  id: string
  name: string
  title: string
  status: 'active' | 'paused'
  model: string
  version: number
  delegates: string[]
  identity: string
  stats: AgentStats
}

export interface OrgGraph {
  nodes: OrgNode[]
  edges: { source: string; source_name: string; target: string | null; target_name: string }[]
  totals: Totals
}

export interface Totals {
  agents: number
  agents_active: number
  runs_total: number
  runs_active: number
  pending_approvals: number
  sessions: number
  spend_usd: number
  spend_today_usd: number
}

export interface OverviewData {
  totals: Totals
  recent_runs: RunSummary[]
  pending_approvals: Approval[]
  org: OrgGraph
}

export interface UsageSummary {
  group_by: string
  totals: { calls: number; prompt_tokens: number; completion_tokens: number; cache_read_tokens: number; cost_usd: number }
  rows: Required<Pick<UsageRow, 'key' | 'label' | 'calls' | 'prompt_tokens' | 'completion_tokens' | 'cache_read_tokens' | 'cost_usd'>>[]
}

export interface ConfigInfo {
  version: string
  workspace: string
  data_dir: string
  host: string
  port: number
  providers: { name: string; type: string; base_url: string; key_present: boolean; models: string[]; api_key_env?: string }[]
  max_concurrent_runs: number
}

// ------------------------------------------------------------------ team
export interface OrgRelation {
  id: string
  parent_agent_id: string
  parent_name: string
  parent_title: string
  child_agent_id: string
  child_name: string
  child_title: string
  created_at: string
}

export interface TeamGroupMember {
  agent_id: string
  name: string
  title: string
  responsibility: string
  added_at: string
}

export interface TeamGroup {
  id: string
  name: string
  purpose: string
  created_at: string
  updated_at: string
  members: TeamGroupMember[]
}

export interface TeamData {
  org: OrgGraph
  relations: OrgRelation[]
  groups: TeamGroup[]
}

// ---------------------------------------------------------------- topics
export type TopicStatus = 'active' | 'waiting' | 'resolved' | 'archived'

export interface TopicBrief {
  summary: string
  facts: string
  next: string
  limitations: string
  version: number
  updated_by: string | null
}

export interface TopicActivity {
  seq: number
  actor: string
  type: string
  payload: Record<string, any>
  ts: string
}

export interface TopicLink {
  id: number
  kind: string
  ref: string
  label: string
  created_at: string
}

export interface TopicParticipant {
  agent_id: string
  name: string
  title: string
  responsibility: string
  added_at: string
}

export interface TopicSummary {
  id: string
  title: string
  status: TopicStatus
  responsible_agent_id: string
  responsible_name: string
  responsible_title: string
  purpose: string
  completion_boundary: string
  brief_version: number
  brief_summary: string
  waiting_on: string
  result_ready_version: number | null
  created_at: string
  updated_at: string
  closed_at: string | null
  participant_count: number
  activity_count: number
}

export interface TopicDetail {
  id: string
  title: string
  purpose: string
  completion_boundary: string
  responsible_agent_id: string
  responsible_name: string
  responsible_title: string
  status: TopicStatus
  brief: TopicBrief
  waiting_on: string
  result_ready_version: number | null
  created_by: string
  created_at: string
  updated_at: string
  closed_at: string | null
  participants: TopicParticipant[]
  links: TopicLink[]
  activity: TopicActivity[]
  added_link_id?: number
}

// ----------------------------------------------------------- automations
export interface Schedule {
  id: string
  name: string
  agent_id: string
  agent_name: string
  cron: string
  timezone: string
  prompt: string
  budget_usd: number | null
  enabled: boolean
  next_run_at: string
  last_run_at: string | null
  last_message_id: string | null
  created_at: string
  updated_at: string
}

export type TriggerKind = 'webhook' | 'github_pull_request' | 'github_workflow_run'

export interface TriggerInfo {
  id: string
  name: string
  agent_id: string
  agent_name: string
  kind: TriggerKind
  config: Record<string, any>
  prompt_template: string
  enabled: boolean
  one_shot: boolean
  state: Record<string, any>
  last_fired_at: string | null
  fire_count: number
  created_at: string
  updated_at: string
  webhook_path: string
  secret: string
}

// -------------------------------------------------------------- channels
export type ChannelProvider = 'mock' | 'slack' | 'feishu' | 'webhook'

export interface ChannelInfo {
  id: string
  name: string
  provider: ChannelProvider
  config: Record<string, any>
  status: 'active' | 'disabled'
  membership_count: number
  active_membership_count: number
  events_path: string
  created_at: string
  updated_at: string
}

export interface ChannelAddress {
  id: string
  channel_id: string
  agent_id: string
  agent_name: string
  external_id: string
  display_name: string
}

export interface ChannelCandidate {
  id: string
  channel_id: string
  external_conversation_id: string
  display_name: string
  conversation_kind: string
  discovered_at: string
}

export interface Membership {
  id: string
  channel_id: string
  channel_name: string
  channel_provider: ChannelProvider
  external_conversation_id: string
  display_name: string
  conversation_kind: 'group' | 'dm'
  agent_id: string
  agent_name: string
  agent_title: string
  purpose: string
  role: string
  guidance: string
  trigger_policy: 'mention' | 'all' | 'none'
  reply_policy: 'final_only' | 'none'
  outbound_policy: 'reply_only' | 'proactive' | 'none'
  trust_domain: string
  status: 'paused' | 'active'
  version: number
  created_at: string
  updated_at: string
}

export interface InboxRow {
  id: string
  channel_id: string
  membership_id: string | null
  external_message_id: string
  external_conversation_id: string
  sender_id: string
  sender_name: string
  body: string
  thread_id: string | null
  mentions: string[]
  status: 'received' | 'queued' | 'ignored' | 'failed' | 'replied' | 'done'
  message_id: string | null
  run_id: string | null
  outbox_id: string | null
  received_at: string
}

export interface OutboxRow {
  id: string
  channel_id: string
  membership_id: string | null
  external_conversation_id: string
  agent_id: string
  run_id: string | null
  inbox_message_id: string | null
  thread_id: string | null
  reply_to_external_id: string | null
  body: string
  status: 'queued' | 'sending' | 'sent' | 'failed'
  attempts: number
  last_error: string | null
  external_message_id: string | null
  created_at: string
  sent_at: string | null
}

// ---------------------------------------------------------------- gateway
export interface GatewayKey {
  id: string
  name: string
  key_prefix: string
  allowed_agents: string[]
  max_budget_usd: number | null
  max_spend_usd: number | null
  max_wait_s: number | null
  rate_limit_rpm: number | null
  calls_total: number
  spend_usd: number
  enabled: boolean
  created_at: string
  updated_at: string
  last_used_at: string | null
}

export interface GatewayKeyCreated extends GatewayKey {
  key: string
}

export interface GatewayCall {
  id: string
  key_id: string | null
  key_name: string | null
  caller: string
  agent: string
  agent_id: string
  run_id: string
  session_id: string
  thread_key: string | null
  run_status: RunStatus | null
  termination_reason: string | null
  cost_usd: number
  created_at: string
}

export interface GatewayThread {
  id: string
  thread_key: string
  agent: string
  agent_id: string
  turn_count: number
  turns: number
  chars: number
  pending: number
  created_at: string
  updated_at: string
}
