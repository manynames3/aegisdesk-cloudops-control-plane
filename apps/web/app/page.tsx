"use client";

import {
  Activity,
  AlertTriangle,
  Check,
  ChevronRight,
  Clock,
  ClipboardList,
  Copy,
  Database,
  DollarSign,
  FileDown,
  KeyRound,
  ListFilter,
  LogIn,
  LogOut,
  Lock,
  Menu,
  MessageSquare,
  Play,
  RefreshCw,
  Server,
  Search as SearchIcon,
  ShieldCheck,
  User,
  X
} from "lucide-react";
import type { LucideIcon } from "lucide-react";
import { FormEvent, useEffect, useMemo, useRef, useState } from "react";
import { IncidentWorkspace } from "./incident-workspace";

import { AgentGate } from "./agentgate";

const AGENTGATE = process.env.NEXT_PUBLIC_AGENTGATE === "local";
const API_BASE = process.env.NEXT_PUBLIC_API_BASE_URL ?? "http://localhost:8000";
const PRODUCT_MODE = process.env.NEXT_PUBLIC_AEGISDESK_MODE ?? "evaluation";
const SHOW_EVALUATION_TOOLS = process.env.NEXT_PUBLIC_SHOW_EVALUATION_TOOLS !== "false" && PRODUCT_MODE !== "production";
const AUTH_TOKEN_KEY = "aegisdesk.cognito.idToken";
const AUTH_ACTOR_KEY = "aegisdesk.cognito.actor";
const PKCE_VERIFIER_KEY = "aegisdesk.pkce.verifier";
const PKCE_STATE_KEY = "aegisdesk.pkce.state";
const PKCE_REDIRECT_KEY = "aegisdesk.pkce.redirectUri";

type Role = "employee" | "manager" | "admin";
type Tab = "incidents" | "investigations" | "actions" | "runbooks" | "integrations" | "settings" | "chat" | "approvals" | "governance" | "evaluations";
type JsonValue = string | number | boolean | null | JsonValue[] | { [key: string]: JsonValue };

type MetricSummary = {
  requests_total: number;
  estimated_spend_usd: number;
  local_model_requests: number;
  cloud_model_requests: number;
  redactions_total: number;
  denied_actions: number;
  approvals_pending: number;
  tool_calls_total: number;
};

type Actor = {
  user_id: string;
  role: Role;
  team: string;
};

type ChatResponse = {
  request_id: string;
  answer: string;
  model_route: {
    provider: string;
    model: string;
    reason: string;
    estimated_cost_usd: number;
    external_call: boolean;
    input_tokens?: number;
    output_tokens?: number;
  };
  redaction: {
    pii_detected: boolean;
    secrets_detected: boolean;
    redacted_text?: string;
    findings: { kind: string; label: string; replacement: string }[];
  };
  policy: {
    decision: "allow" | "deny" | "approval_required";
    reason: string;
    policy_name: string;
    metadata?: Record<string, JsonValue>;
  };
  tool_calls: {
    tool_call_id: string;
    name: string;
    status: "allowed" | "blocked" | "approval_required";
    policy: {
      decision: "allow" | "deny" | "approval_required";
      reason: string;
      policy_name: string;
    };
    result: Record<string, JsonValue>;
  }[];
  incident_context?: IncidentContext | null;
  knowledge_citations: KnowledgeCitation[];
  answer_sources: AnswerSource[];
  clarification?: ClarificationResult | null;
  trusted_source_score?: TrustedSourceScore;
  trace_id: string;
};

type ClarificationResult = {
  status: "complete" | "partial_guidance" | "blocked_pending_details";
  risk_level: "low" | "medium" | "high";
  missing_fields: string[];
  questions: string[];
  can_answer_partially: boolean;
  blocks_tool_call: boolean;
  reason: string;
};

type TrustedSourceScore = {
  score: number;
  trusted_source_found: boolean;
  source_freshness: "fresh" | "stale" | "unknown";
  external_model_used: boolean;
  sensitive_data_sent_externally: boolean;
  policy_result: string;
  rationale: string[];
};

type AnswerSource = {
  kind: "local_control" | "model" | "knowledge" | "operational_context" | "tool" | "policy" | "cost" | "clarification";
  name: string;
  detail: string;
  trusted: boolean;
};

type KnowledgeCitation = {
  doc_id: string;
  title: string;
  source_path: string;
  section: string;
  owner: string;
  last_reviewed: string;
  excerpt: string;
};

type IncidentContext = {
  incident_id: string;
  source: "seeded_cloudwatch_logs" | "cloudwatch_logs" | "incident_context_unavailable";
  log_group: string;
  query: string;
  suspected_cause: string;
  entries: {
    timestamp: string;
    level: "INFO" | "WARN" | "ERROR";
    service: string;
    message: string;
  }[];
};

type AuditEvent = {
  event_id: string;
  request_id: string;
  timestamp: string;
  actor: Actor;
  event_type: string;
  summary: string;
  trace_id: string;
  metadata: Record<string, JsonValue>;
};

type RequestReplay = {
  request_id: string;
  trace_id: string;
  actor?: Actor | null;
  prompt?: string | null;
  sanitized_prompt?: string | null;
  redaction?: ChatResponse["redaction"] | null;
  policy_input: Record<string, JsonValue>;
  policy?: ChatResponse["policy"] | null;
  model_route?: ChatResponse["model_route"] | null;
  tool_calls: ChatResponse["tool_calls"];
  answer_sources: AnswerSource[];
  knowledge_citations: KnowledgeCitation[];
  clarification?: ClarificationResult | null;
  trusted_source_score?: TrustedSourceScore | null;
  answer_preview?: string | null;
  audit_events: AuditEvent[];
};

type AbuseControls = {
  api_gateway_throttling_rate_limit: number;
  api_gateway_throttling_burst_limit: number;
  max_request_chars: number;
  quota_window_seconds: number;
  role_quotas: Record<string, number>;
  cloud_model_kill_switch: boolean;
  bedrock_enabled: boolean;
  request_body_limit_note: string;
};

type SetupStatus = {
  mode: "production" | "evaluation";
  evaluation_state_controls: boolean;
  auth: {
    mode: string;
    persona_issuer_enabled: boolean;
    cognito_configured: boolean;
    jwks_configured: boolean;
  };
  policy: {
    mode: string;
    ready: boolean;
    engine?: string;
  };
  models: {
    bedrock_enabled: boolean;
    bedrock_model_id: string;
    cloud_model_kill_switch: boolean;
  };
  data: {
    store_backend: string;
    dynamodb_configured: boolean;
    store_ready: boolean;
    audit_retention_days: number;
    audit_export_max_events: number;
  };
  data_boundary?: {
    mode: string;
    sanitized_only_audit: boolean;
    external_models_allowed: boolean;
    fixture_data_allowed: boolean;
    real_integrations_required: boolean;
  };
  integrations: {
    ticket_adapter: string;
    jira_configured: boolean;
    servicenow_configured: boolean;
    cost_explorer_enabled: boolean;
    cost_explorer_scope: string;
    incident_context_adapter: string;
    cloudwatch_configured: boolean;
    cloudwatch_logs_enabled: boolean;
    cloudwatch_query_limit?: number;
    cloudwatch_query_lookback_minutes?: number;
    access_request_adapter: string;
  };
};

type Approval = {
  approval_id: string;
  request_id: string;
  resource: string;
  permission: string;
  reason: string;
  risk_level: "low" | "medium" | "high";
  status: "pending" | "approved" | "denied";
  policy_reason: string;
  created_at: string;
  requester: {
    user_id: string;
    role: Role;
    team: string;
  };
  decided_by?: string | null;
  decided_at?: string | null;
};

type PersonaTokenResponse = {
  access_token: string;
  actor: {
    user_id: string;
    role: Role;
    team: string;
  };
};

type AuthActor = PersonaTokenResponse["actor"];

type HostedAuthConfig = {
  client_id: string;
  authorization_endpoint: string;
  logout_endpoint: string;
  scopes: string[];
};

type HostedLogin = {
  actor: AuthActor;
  username: string;
  password: string;
  config: HostedAuthConfig;
  authorizationUrl: string;
};

type OAuthExchangeResponse = {
  id_token: string;
  actor: AuthActor;
};

type Message = {
  role: "user" | "assistant";
  text: string;
  response?: ChatResponse;
  tone?: "normal" | "error";
};

type ApiFailure = Error & {
  status?: number;
  detail?: string;
};

const prompts = [
  {
    label: "Incident",
    icon: Activity,
    text: "The checkout service is timing out. What should I check first?"
  },
  {
    label: "Secret",
    icon: Lock,
    text: "Here is the error log with token=sample-secret-value and customer@example.test. Why is this failing?"
  },
  {
    label: "Ticket",
    icon: ClipboardList,
    text: "Create a SEV-2 ticket for the VPN outage affecting remote employees. Impact: users cannot connect to corporate VPN. Assign it to CloudOps."
  },
  {
    label: "Access",
    icon: KeyRound,
    text: "I need temporary read-only access to the production payments database for INC-1042. Duration: 2 hours. Business reason: inspect connection pool metrics during active incident. Approver: payments manager."
  },
  {
    label: "Cost",
    icon: DollarSign,
    text: "Why did our AI and cloud costs spike this week?"
  }
];

const walkthroughSteps = [
  {
    title: "Redact a sensitive log",
    detail: "Submit a log with a token and customer email, then show the redaction badge and local route.",
    role: "employee" as Role,
    tab: "chat" as Tab
  },
  {
    title: "Route scoped access for approval",
    detail: "Show the required access details, manager approval route, and audit record.",
    role: "employee" as Role,
    tab: "chat" as Tab
  },
  {
    title: "Review as a manager",
    detail: "Inspect the requester and scope before approving or denying access.",
    role: "manager" as Role,
    tab: "approvals" as Tab
  },
  {
    title: "Review routing and audit trail",
    detail: "Inspect recorded decisions and the configured model route.",
    role: "admin" as Role,
    tab: "governance" as Tab
  }
];

const initialMetrics: MetricSummary = {
  requests_total: 0,
  estimated_spend_usd: 0,
  local_model_requests: 0,
  cloud_model_requests: 0,
  redactions_total: 0,
  denied_actions: 0,
  approvals_pending: 0,
  tool_calls_total: 0
};

export default function Home() {
  const [tab, setTab] = useState<Tab>(AGENTGATE ? "approvals" : "incidents");
  const [role, setRole] = useState<Role>("employee");
  const [message, setMessage] = useState(prompts[0].text);
  const [messages, setMessages] = useState<Message[]>([]);
  const [metrics, setMetrics] = useState<MetricSummary>(initialMetrics);
  const [metricsAvailable, setMetricsAvailable] = useState(false);
  const [operationalError, setOperationalError] = useState("");
  const [operationalLoading, setOperationalLoading] = useState(true);
  const [events, setEvents] = useState<AuditEvent[]>([]);
  const [approvals, setApprovals] = useState<Approval[]>([]);
  const [abuseControls, setAbuseControls] = useState<AbuseControls | null>(null);
  const [setupStatus, setSetupStatus] = useState<SetupStatus | null>(null);
  const [selectedReplay, setSelectedReplay] = useState<RequestReplay | null>(null);
  const [isReplayLoading, setIsReplayLoading] = useState(false);
  const [isSending, setIsSending] = useState(false);
  const [apiStatus, setApiStatus] = useState<"checking" | "ok" | "offline">("checking");
  const [authToken, setAuthToken] = useState<string | null>(null);
  const [authActor, setAuthActor] = useState<AuthActor | null>(null);
  const [hostedLogin, setHostedLogin] = useState<HostedLogin | null>(null);
  const [authNotice, setAuthNotice] = useState("");
  const [exportNotice, setExportNotice] = useState("");
  const [isPreparingLogin, setIsPreparingLogin] = useState(false);
  const [walkthroughOpen, setWalkthroughOpen] = useState(false);
  const [walkthroughStep, setWalkthroughStep] = useState(0);
  const [eventFilters, setEventFilters] = useState({
    requestId: "",
    user: "",
    decision: "any",
    route: "any",
    tool: ""
  });

  const activeRole = authActor?.role ?? role;
  const canApprove = activeRole === "manager" || activeRole === "admin";
  const canManageState = activeRole === "admin" && setupStatus?.evaluation_state_controls;
  const [navigationOpen, setNavigationOpen] = useState(false);
  const [decisionPending, setDecisionPending] = useState(false);
  const [actionError, setActionError] = useState("");
  const [workspaceRevision, setWorkspaceRevision] = useState(0);
  const refreshVersion = useRef(0);
  const identityVersion = useRef(0);
  const initialized = useRef(false);
  const [authReady, setAuthReady] = useState(false);
  const signedOut = !SHOW_EVALUATION_TOOLS && !authToken;

  async function authHeaders(selectedRole = activeRole): Promise<HeadersInit> {
    if (authToken && authActor?.role === selectedRole) {
      return {
        Authorization: `Bearer ${authToken}`,
        "Content-Type": "application/json"
      };
    }

    if (!SHOW_EVALUATION_TOOLS) {
      const error = new Error("Company SSO required.") as ApiFailure;
      error.status = 401;
      error.detail = "company_sso_required";
      throw error;
    }

    const response = await fetch(`${API_BASE}/auth/persona-token`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        role: selectedRole,
        team: selectedRole === "admin" ? "platform" : "payments"
      })
    });

    if (!response.ok) {
      throw await apiFailureFromResponse(response, "Could not prepare evaluation access.");
    }

    const token = (await response.json()) as PersonaTokenResponse;
    return {
      Authorization: `Bearer ${token.access_token}`,
      "Content-Type": "application/json"
    };
  }

  async function refreshData() {
    const version = ++refreshVersion.current;
    setOperationalLoading(true);
    setOperationalError("");
    setMetricsAvailable(false);
    try {
      const [health, setup] = await Promise.all([fetch(`${API_BASE}/health`), fetch(`${API_BASE}/setup/status`)]);
      const config = setup.ok ? await setup.json() : null;
      if (version !== refreshVersion.current) return;
      setApiStatus(health.ok ? "ok" : "offline");
      setSetupStatus(config);
      if (signedOut || activeRole === "employee") {
        setOperationalError(signedOut ? "Sign in to access this workspace." : "Approval and governance records require a manager or admin.");
        return;
      }
      const headers = await authHeaders();
      const read = async (path: string) => {
        const response = await fetch(`${API_BASE}${path}`, { headers });
        if (!response.ok) throw await apiFailureFromResponse(response, "Operational data unavailable. Refresh to retry.");
        return response.json();
      };
      const [summary, history, queue, controls] = await Promise.all([
        activeRole === "admin" ? read("/metrics/summary") : null,
        read("/events"), read("/approvals"), read("/controls/abuse")
      ]);
      if (version !== refreshVersion.current) return;
      setMetrics(summary ?? initialMetrics);
      setMetricsAvailable(Boolean(summary));
      setEvents(history.events);
      setApprovals(queue.approvals);
      setAbuseControls(controls);
    } catch (failure) {
      if (version !== refreshVersion.current) return;
      setOperationalError(formatApiFailure(failure));
      if (!isHttpApiFailure(failure)) setApiStatus("offline");
    } finally {
      if (version === refreshVersion.current) setOperationalLoading(false);
    }
  }

  useEffect(() => {
    if (initialized.current) return;
    initialized.current = true;
    void initializeHostedAuth().finally(() => setAuthReady(true));
  }, []);

  useEffect(() => {
    if (!authReady) return;
    identityVersion.current++;
    setEvents([]);
    setApprovals([]);
    setMetrics(initialMetrics);
    setAbuseControls(null);
    setSelectedReplay(null);
    setExportNotice("");
    setActionError("");
    void refreshData();
    return () => { refreshVersion.current++; };
  }, [authReady, role, authToken]);

  async function initializeHostedAuth() {
    // Retire persistent sessions from older builds.
    localStorage.removeItem(AUTH_TOKEN_KEY);
    localStorage.removeItem(AUTH_ACTOR_KEY);
    const params = new URLSearchParams(window.location.search);
    const error = params.get("error");
    const code = params.get("code");
    const state = params.get("state");

    if (error) {
      setAuthNotice(`Cognito sign-in failed: ${error}`);
      window.history.replaceState({}, document.title, window.location.pathname);
      return;
    }

    if (code) {
      const expectedState = sessionStorage.getItem(PKCE_STATE_KEY);
      const verifier = sessionStorage.getItem(PKCE_VERIFIER_KEY);
      const redirectUri = sessionStorage.getItem(PKCE_REDIRECT_KEY) ?? window.location.origin;

      if (!verifier || !expectedState || state !== expectedState) {
        setAuthNotice("Cognito callback could not be verified. Start sign-in again.");
        return;
      }

      try {
        const response = await fetch(`${API_BASE}/auth/oauth/exchange`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ code, code_verifier: verifier, redirect_uri: redirectUri })
        });

        if (!response.ok) throw await apiFailureFromResponse(response, "Cognito code exchange failed.");

        const body = (await response.json()) as OAuthExchangeResponse;
        sessionStorage.setItem(AUTH_TOKEN_KEY, body.id_token);
        sessionStorage.removeItem(PKCE_VERIFIER_KEY);
        sessionStorage.removeItem(PKCE_STATE_KEY);
        sessionStorage.removeItem(PKCE_REDIRECT_KEY);
        setAuthToken(body.id_token);
        setAuthActor(body.actor);
        setRole(body.actor.role);
        setAuthNotice("Signed in through Cognito Hosted UI. Backend API calls now use the Cognito ID token.");
      } catch (error) {
        setAuthNotice(formatApiFailure(error));
      } finally {
        window.history.replaceState({}, document.title, window.location.pathname);
      }
      return;
    }

    const storedToken = sessionStorage.getItem(AUTH_TOKEN_KEY);
    if (storedToken) {
      try {
        const response = await fetch(`${API_BASE}/auth/me`, { headers: { Authorization: `Bearer ${storedToken}` } });
        if (!response.ok) throw new Error("Session expired");
        const actor = await response.json() as AuthActor;
        setAuthToken(storedToken);
        setAuthActor(actor);
        setRole(actor.role);
      } catch {
        sessionStorage.removeItem(AUTH_TOKEN_KEY);
        setAuthNotice("Session could not be verified. Sign in again.");
      }
    }
  }

  async function prepareHostedLogin(selectedRole: Role) {
    setIsPreparingLogin(true);
    setAuthNotice("");
    try {
      const verifier = randomBase64Url(64);
      const state = randomBase64Url(32);
      const challenge = await pkceChallenge(verifier);
      const redirectUri = window.location.origin;
      const response = await fetch(`${API_BASE}/auth/hosted-ui-login`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          role: selectedRole,
          team: selectedRole === "admin" ? "platform" : "payments"
        })
      });

      if (!response.ok) throw await apiFailureFromResponse(response, "Could not prepare Cognito Hosted UI sign-in.");

      const body = (await response.json()) as Omit<HostedLogin, "authorizationUrl">;
      const params = new URLSearchParams({
        client_id: body.config.client_id,
        code_challenge: challenge,
        code_challenge_method: "S256",
        login_hint: body.username,
        redirect_uri: redirectUri,
        response_type: "code",
        scope: body.config.scopes.join(" "),
        state
      });

      sessionStorage.setItem(PKCE_VERIFIER_KEY, verifier);
      sessionStorage.setItem(PKCE_STATE_KEY, state);
      sessionStorage.setItem(PKCE_REDIRECT_KEY, redirectUri);
      setHostedLogin({ ...body, authorizationUrl: `${body.config.authorization_endpoint}?${params.toString()}` });
      setRole(selectedRole);
      setAuthNotice("Temporary evaluation credentials are ready. Open Cognito Hosted UI and sign in there.");
    } catch (error) {
      setAuthNotice(formatApiFailure(error));
    } finally {
      setIsPreparingLogin(false);
    }
  }

  async function startCompanySignIn() {
    setIsPreparingLogin(true);
    setAuthNotice("");
    try {
      const verifier = randomBase64Url(64);
      const state = randomBase64Url(32);
      const challenge = await pkceChallenge(verifier);
      const redirectUri = window.location.origin;
      const response = await fetch(`${API_BASE}/auth/hosted-ui-config`);

      if (!response.ok) throw await apiFailureFromResponse(response, "Company SSO is unavailable.");

      const config = (await response.json()) as HostedAuthConfig;
      const params = new URLSearchParams({
        client_id: config.client_id,
        code_challenge: challenge,
        code_challenge_method: "S256",
        redirect_uri: redirectUri,
        response_type: "code",
        scope: config.scopes.join(" "),
        state
      });

      sessionStorage.setItem(PKCE_VERIFIER_KEY, verifier);
      sessionStorage.setItem(PKCE_STATE_KEY, state);
      sessionStorage.setItem(PKCE_REDIRECT_KEY, redirectUri);
      window.location.assign(`${config.authorization_endpoint}?${params.toString()}`);
    } catch (error) {
      setAuthNotice(formatApiFailure(error));
    } finally {
      setIsPreparingLogin(false);
    }
  }

  async function signOut() {
    sessionStorage.removeItem(AUTH_TOKEN_KEY);
    identityVersion.current++;
    setAuthToken(null);
    setAuthActor(null);
    setRole("employee");
    setMessages([]);
    setMessage("");
    setHostedLogin(null);
    setTab(AGENTGATE ? "approvals" : "incidents");
    setAuthNotice("Signed out locally.");
    const logoutEndpoint = await getHostedLogoutEndpoint();

    if (logoutEndpoint) {
      const params = new URLSearchParams({
        client_id: logoutEndpoint.clientId,
        logout_uri: window.location.origin
      });
      window.location.assign(`${logoutEndpoint.url}?${params.toString()}`);
    }
  }

  async function getHostedLogoutEndpoint(): Promise<{ url: string; clientId: string } | null> {
    try {
      const response = await fetch(`${API_BASE}/auth/hosted-ui-config`);
      if (!response.ok) return null;
      const config = (await response.json()) as HostedAuthConfig;
      return { url: config.logout_endpoint, clientId: config.client_id };
    } catch {
      return null;
    }
  }

  function openHostedLogin() {
    if (hostedLogin) {
      window.location.assign(hostedLogin.authorizationUrl);
    }
  }

  async function submitMessage(text: string, selectedRole = activeRole) {
    const headers = await authHeaders(selectedRole);
    const response = await fetch(`${API_BASE}/chat`, {
      method: "POST",
      headers,
      body: JSON.stringify({
        message: text,
        context: contextForPrompt(text)
      })
    });

    if (!response.ok) {
      throw await apiFailureFromResponse(response, "Chat request failed.");
    }

    return (await response.json()) as ChatResponse;
  }

  async function loadReplay(requestId: string) {
    const version = identityVersion.current;
    setIsReplayLoading(true);
    try {
      const headers = await authHeaders();
      const response = await fetch(`${API_BASE}/requests/${requestId}/replay`, { headers });
      if (!response.ok) throw await apiFailureFromResponse(response, "Request replay is unavailable.");
      const replay = await response.json();
      if (version === identityVersion.current) setSelectedReplay(replay);
    } catch (error) {
      if (version === identityVersion.current) {
        setSelectedReplay(null);
        setActionError(formatApiFailure(error));
      }
    } finally {
      setIsReplayLoading(false);
    }
  }

  async function sendChat(event?: FormEvent) {
    event?.preventDefault();
    const trimmed = message.trim();
    if (!trimmed || isSending) return;

    const version = identityVersion.current;
    setIsSending(true);
    setMessages((current) => [...current, { role: "user", text: trimmed }]);

    try {
      const body = await submitMessage(trimmed);
      if (version !== identityVersion.current) return;
      setMessages((current) => [...current, { role: "assistant", text: body.answer, response: body }]);
      await refreshData();
    } catch (error) {
      if (version !== identityVersion.current) return;
      setMessages((current) => [
        ...current,
        {
          role: "assistant",
          tone: "error",
          text: formatApiFailure(error)
        }
      ]);
      if (!isHttpApiFailure(error)) {
        setApiStatus("offline");
      }
    } finally {
      setIsSending(false);
    }
  }

  async function decideApproval(approvalId: string, action: "approve" | "deny") {
    if (!canApprove || decisionPending) return;
    const version = identityVersion.current;
    setDecisionPending(true);
    setActionError("");
    try {
      const headers = await authHeaders();
      const response = await fetch(`${API_BASE}/approvals/${approvalId}/${action}`, { method: "POST", headers });
      if (!response.ok) throw await apiFailureFromResponse(response, "Decision not confirmed.");
    } catch (error) {
      if (version === identityVersion.current) setActionError(formatApiFailure(error));
    } finally {
      if (version === identityVersion.current) await refreshData();
      setDecisionPending(false);
    }
  }

  async function exportAudit(format: "json" | "csv") {
    setExportNotice("");
    try {
      const version = identityVersion.current;
      const headers = await authHeaders(activeRole);
      const response = await fetch(`${API_BASE}/audit/export?format=${format}`, { headers });
      if (!response.ok) throw await apiFailureFromResponse(response, "Audit export failed.");

      const blob = await response.blob();
      if (version !== identityVersion.current) return;
      const href = URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = href;
      link.download = `aegisdesk-audit-export.${format}`;
      document.body.appendChild(link);
      link.click();
      link.remove();
      URL.revokeObjectURL(href);
      setExportNotice(`Audit ${format.toUpperCase()} export generated from the current governed event window.`);
    } catch (error) {
      setExportNotice(formatApiFailure(error));
    }
  }

  async function changeEvaluationState(action: "seed" | "reset") {
    if (!canManageState || !window.confirm("Replace all temporary workspace records?")) return;
    const version = identityVersion.current;
    setActionError("");
    try {
      const headers = await authHeaders();
      const response = await fetch(`${API_BASE}/admin/${action}`, { method: "POST", headers });
      if (!response.ok) throw await apiFailureFromResponse(response, "Workspace update failed.");
      if (version !== identityVersion.current) return;
      setMessages([]);
      setSelectedReplay(null);
      setWorkspaceRevision((revision) => revision + 1);
      await refreshData();
    } catch (error) {
      if (version === identityVersion.current) setActionError(formatApiFailure(error));
    }
  }

  async function runWalkthroughStep(index: number) {
    if (authToken || isSending) return;
    const step = walkthroughSteps[index];
    setWalkthroughOpen(true);
    setWalkthroughStep(index);
    setRole(step.role);
    setTab(step.tab);
    if (index > 1) {
      if (step.role === activeRole) await refreshData();
      return;
    }

    const prompt = index === 0 ? prompts[1].text : prompts[3].text;
    setMessage(prompt);
    setIsSending(true);
    setMessages([{ role: "user", text: prompt }]);
    try {
      const body = await submitMessage(prompt, "employee");
      setMessages((current) => [...current, { role: "assistant", text: body.answer, response: body }]);
    } catch (error) {
      setActionError(formatApiFailure(error));
    } finally {
      setIsSending(false);
    }
  }

  const latestResponse = useMemo(
    () => [...messages].reverse().find((item) => item.response)?.response,
    [messages]
  );

  const filteredEvents = useMemo(() => {
    return events.filter((event) => {
      const requestMatch = event.request_id.toLowerCase().includes(eventFilters.requestId.toLowerCase().trim());
      const userMatch = event.actor.user_id.toLowerCase().includes(eventFilters.user.toLowerCase().trim());
      const decisionMatch =
        eventFilters.decision === "any" ||
        (eventFilters.decision === "allow" && event.event_type.includes("allowed")) ||
        (eventFilters.decision === "deny" && event.event_type.includes("denied")) ||
        (eventFilters.decision === "approval_required" && event.event_type.includes("approval"));
      const routeMatch =
        eventFilters.route === "any" ||
        String(event.metadata.provider ?? "").toLowerCase() === eventFilters.route ||
        String(event.metadata.model ?? "").toLowerCase().includes(eventFilters.route);
      const toolMatch =
        !eventFilters.tool.trim() ||
        String(event.metadata.tool ?? "").toLowerCase().includes(eventFilters.tool.toLowerCase().trim());

      return requestMatch && userMatch && decisionMatch && routeMatch && toolMatch;
    });
  }, [events, eventFilters]);

  return (
    <main className="shell">
      <aside className={`sidebar${navigationOpen ? " navigationOpen" : ""}`}>
        <div className="brand">
          <img className="brandWordmark" src="/brand/aegisdesk-wordmark.svg" alt="AegisDesk" width={1174} height={224} />
          <span>CloudOps Control Plane</span>
        </div>

        <button type="button" className="menuToggle" aria-expanded={navigationOpen} aria-label="Navigation and access"
          aria-controls="primaryNavigation" onClick={() => setNavigationOpen((open) => !open)}>
          {navigationOpen ? <X size={22} /> : <Menu size={22} />}
        </button>
        <nav id="primaryNavigation" className="tabs" aria-label="Primary" onClick={() => setNavigationOpen(false)}>
          <TabButton icon={AlertTriangle} label="Incidents" active={tab === "incidents"} onClick={() => setTab("incidents")} />
          <TabButton icon={SearchIcon} label="Investigations" active={tab === "investigations"} onClick={() => setTab("investigations")} />
          <TabButton icon={ShieldCheck} label="Actions" active={tab === "actions"} onClick={() => setTab("actions")} />
          <TabButton icon={ClipboardList} label="Runbooks" active={tab === "runbooks"} onClick={() => setTab("runbooks")} />
          <TabButton icon={MessageSquare} label="Chat" active={tab === "chat"} onClick={() => setTab("chat")} />
          <TabButton icon={KeyRound} label="Approvals" active={tab === "approvals"} onClick={() => setTab("approvals")} />
          <TabButton icon={Database} label="Governance" active={tab === "governance"} onClick={() => setTab("governance")} />
          <TabButton icon={Server} label="Integrations" active={tab === "integrations"} onClick={() => setTab("integrations")} />
          <TabButton icon={Lock} label="Settings" active={tab === "settings"} onClick={() => setTab("settings")} />
          <TabButton icon={ShieldCheck} label="Evaluations" active={tab === "evaluations"} onClick={() => setTab("evaluations")} />
        </nav>

        <div className="identityPanel">
          <span>Access</span>
          {authActor ? (
            <div className="signedIdentity">
              <strong>{AGENTGATE ? "Local reviewer" : "Cognito Hosted UI"}</strong>
              <small>{authActor.user_id}</small>
              <small>{authActor.role} - {authActor.team}</small>
              <button onClick={signOut} type="button">
                <LogOut size={15} />
                Sign out
              </button>
            </div>
          ) : AGENTGATE ? <small>Use your local reviewer file in Approvals.</small> : SHOW_EVALUATION_TOOLS ? (
            <>
              <small className="identityHint">Evaluation access only. Use non-sensitive test data.</small>
              {setupStatus?.auth.cognito_configured && (
                <div className="hostedButtons">
                  {(["employee", "manager", "admin"] as Role[]).map((option) => (
                    <button disabled={isPreparingLogin} key={option} onClick={() => prepareHostedLogin(option)} type="button">
                      <LogIn size={15} />
                      {option}
                    </button>
                  ))}
                </div>
              )}
              {hostedLogin && (
                <div className="credentialBox">
                  <strong>Temporary sign-in details</strong>
                  <span>{hostedLogin.username}</span>
                  <code>{hostedLogin.password}</code>
                  <button onClick={() => navigator.clipboard.writeText(`${hostedLogin.username}\n${hostedLogin.password}`)} type="button">
                    <Copy size={15} />
                    Copy
                  </button>
                  <button className="primaryMini" onClick={openHostedLogin} type="button">
                    <LogIn size={15} />
                    Open Hosted UI
                  </button>
                </div>
              )}
              <details className="shortcutPanel">
                <summary>Evaluation shortcut</summary>
                <div className="segmented">
                  {(["employee", "manager", "admin"] as Role[]).map((option) => (
                    <button
                      key={option}
                      className={role === option ? "selected" : ""}
                      disabled={isSending || decisionPending}
                      onClick={() => {
                        if (role !== option) {
                          setMessages([]);
                          setMessage(prompts[0].text);
                          setHostedLogin(null);
                          setRole(option);
                        }
                        setNavigationOpen(false);
                      }}
                      type="button"
                    >
                      {option}
                    </button>
                  ))}
                </div>
              </details>
            </>
          ) : (
            <div className="productionIdentity">
              <strong>Company SSO required</strong>
              <small>Configure Cognito or another JWKS-compatible identity provider for production use.</small>
              <button disabled={isPreparingLogin} onClick={startCompanySignIn} type="button">
                <LogIn size={15} />
                Sign in with SSO
              </button>
            </div>
          )}
          {authNotice && <small className="authNotice">{authNotice}</small>}
        </div>

        <div className={`status ${apiStatus}`}>
          <span />
          API {apiStatus}
        </div>
      </aside>

      <section className="workspace">
        <header className="topbar">
          <div>
            <p>{PRODUCT_MODE === "production" ? "Production workspace" : "Self-hosted evaluation workspace"}</p>
            <h1>{tabTitle(tab)}</h1>
          </div>
          <div className="topActions">
            {SHOW_EVALUATION_TOOLS && !authToken && (
              <button className="secondary" onClick={() => setWalkthroughOpen((current) => !current)} type="button">
                <Play size={16} />
                Walkthrough
              </button>
            )}
            {!(AGENTGATE && tab === "approvals") && <button className="iconButton" onClick={() => refreshData()} title="Refresh" type="button">
              <RefreshCw size={18} />
            </button>}
            {canManageState && (
              <>
                <button className="secondary" onClick={() => changeEvaluationState("seed")} type="button">Seed data</button>
                <button className="secondary" onClick={() => changeEvaluationState("reset")} type="button">Reset</button>
              </>
            )}
          </div>
        </header>

        {actionError && <div className="incidentError" role="alert">{actionError}</div>}
        {SHOW_EVALUATION_TOOLS && !authToken && walkthroughOpen && (
          <GuidedWalkthrough
            activeStep={walkthroughStep}
            isRunning={isSending}
            onRun={runWalkthroughStep}
            onClose={() => setWalkthroughOpen(false)}
          />
        )}

        {(["incidents", "investigations", "actions", "runbooks"] as Tab[]).includes(tab) && authReady && (
          signedOut ? <section className="incidentWorkspace">
            <h2>Sign in to your workspace</h2>
            <button type="button" disabled={isPreparingLogin} onClick={startCompanySignIn}><LogIn size={16} /> Sign in with SSO</button>
          </section> : <IncidentWorkspace key={`${authActor?.user_id ?? role}:${tab}:${workspaceRevision}`} apiBase={API_BASE}
            headers={authHeaders} identityKey={authActor?.user_id ?? role}
            jiraAvailable={setupStatus?.integrations.ticket_adapter === "jira" && setupStatus.integrations.jira_configured}
            mode={tab as "incidents" | "investigations" | "actions" | "runbooks"} />
        )}

        {(tab === "integrations" || tab === "settings") && <section className="incidentWorkspace"><h2>{tab === "integrations" ? "Integration configuration" : "Workspace controls"}</h2>{!setupStatus ? <p role="status">Setup status unavailable. Retry using Refresh.</p> : tab === "integrations" ? <><p>Configuration does not establish connectivity. Successful case evidence collection and confirmed ticket outcomes are recorded in each incident timeline.</p><div className="incidentTableScroll"><table className="incidentTable"><thead><tr><th>Service</th><th>Configuration</th><th>Capability</th><th>Live verification</th></tr></thead><tbody><tr><td>CloudWatch</td><td>{setupStatus.integrations.cloudwatch_logs_enabled ? "Configured" : "Unavailable"}</td><td>Read-only bounded Logs Insights queries</td><td>Inspect incident evidence collection timestamp</td></tr><tr><td>Jira</td><td>{setupStatus.integrations.jira_configured ? "Configured" : "Unavailable"}</td><td>Approved incident ticket creation</td><td>Inspect verified incident ticket outcome</td></tr><tr><td>ServiceNow</td><td>{setupStatus.integrations.servicenow_configured ? "Configured" : "Unavailable"}</td><td>Existing governed chat adapter</td><td>Not verified by this screen</td></tr><tr><td>Datadog / Okta / Identity Center</td><td>Unavailable</td><td>Extension interfaces only</td><td>Not implemented</td></tr></tbody></table></div></> : <dl className="incidentFacts"><dt>Identity</dt><dd>{setupStatus.auth.mode}</dd><dt>Evaluation personas</dt><dd>{setupStatus.auth.persona_issuer_enabled ? "Enabled - evaluation access" : "Disabled"}</dd><dt>Policy engine</dt><dd>{setupStatus.policy.mode} / {setupStatus.policy.ready ? "ready" : "unavailable"}</dd><dt>Storage</dt><dd>{setupStatus.data.store_backend} / {setupStatus.data.store_ready ? "ready" : "unavailable"}</dd><dt>Customer data boundary</dt><dd>{setupStatus.data_boundary?.mode ?? "Unavailable"}</dd><dt>Bedrock</dt><dd>{setupStatus.models.bedrock_enabled ? "Configured" : "Disabled"} / {setupStatus.models.cloud_model_kill_switch ? "kill switch active" : "kill switch inactive"}</dd><dt>Incident AI analysis</dt><dd>Not enabled. Operator notes and unverified hypotheses are recorded independently of model availability.</dd></dl>}</section>}

        {tab === "chat" && (
          <>
            {messages.length === 0 && !walkthroughOpen && (
              <FirstRunPanel
                requiresSignIn={!SHOW_EVALUATION_TOOLS && !authToken}
                onOpenWalkthrough={SHOW_EVALUATION_TOOLS && !authToken ? () => setWalkthroughOpen(true) : undefined}
                onSelectPrompt={(prompt) => setMessage(prompt)}
                onSignIn={startCompanySignIn}
              />
            )}
            <div className="chatGrid">
            <section className="panel chatPanel">
              <div className="promptBar">
                {prompts.map((prompt) => {
                  const Icon = prompt.icon;
                  return (
                    <button key={prompt.label} onClick={() => setMessage(prompt.text)} type="button">
                      <Icon size={16} />
                      {prompt.label}
                    </button>
                  );
                })}
              </div>

              <div className="transcript">
                {messages.length === 0 && (
                  <div className="emptyState">
                    <ShieldCheck size={34} />
                    <span>Submit a CloudOps request.</span>
                  </div>
                )}
                {messages.map((item, index) => (
                  <div className={`bubble ${item.role} ${item.tone === "error" ? "error" : ""}`} key={`${item.role}-${index}`}>
                    <p>{item.text}</p>
                    {item.response && <ResponseMeta response={item.response} />}
                    {item.response?.clarification && item.response.clarification.status !== "complete" && (
                      <ClarificationPanel clarification={item.response.clarification} />
                    )}
                    {item.response?.trusted_source_score && <TrustedScore score={item.response.trusted_source_score} compact />}
                    {item.response?.answer_sources?.length ? <AnswerSources sources={item.response.answer_sources} /> : null}
                    {item.response?.knowledge_citations?.length ? (
                      <KnowledgeCitations citations={item.response.knowledge_citations} />
                    ) : null}
                    {item.response?.incident_context && <IncidentEvidence context={item.response.incident_context} />}
                  </div>
                ))}
              </div>

              <form className="composer" onSubmit={sendChat}>
                <textarea value={message} onChange={(event) => setMessage(event.target.value)} rows={3} />
                <button disabled={isSending || (!SHOW_EVALUATION_TOOLS && !authToken)} type="submit">
                  <MessageSquare size={18} />
                  {!SHOW_EVALUATION_TOOLS && !authToken ? "Sign in first" : "Send"}
                </button>
              </form>
            </section>

            <aside className="panel decisionPanel">
              <h2>Decision Trail</h2>
              {latestResponse ? <DecisionTrail response={latestResponse} /> : <span className="muted">No request yet.</span>}
            </aside>
            </div>
          </>
        )}

        {AGENTGATE && tab === "approvals" && authReady && (
          <AgentGate key={authActor?.user_id ?? "signed-out"} api={API_BASE} token={authToken} onLogin={async (token) => {
            const response = await fetch(API_BASE + "/auth/me", {headers: {Authorization: "Bearer " + token}});
            if (!response.ok) throw new Error();
            const actor = await response.json() as AuthActor;
            if (actor.role !== "manager" && actor.role !== "admin") throw new Error();
            setAuthActor(actor);
            setRole(actor.role);
            setAuthToken(token);
          }} />
        )}
        {!(AGENTGATE && tab === "approvals") && ["approvals", "governance", "evaluations"].includes(tab) && operationalError && <div role="alert" className="incidentError">{operationalError}</div>}
        {["approvals", "governance", "evaluations"].includes(tab) && operationalLoading && <p role="status">Loading operational data...</p>}
        {!AGENTGATE && tab === "approvals" && !operationalError && !operationalLoading && (
          <section className="panel">
            <div className="sectionHeader">
              <h2>Approval Queue</h2>
              <span>{approvals.filter((item) => item.status === "pending").length} pending</span>
            </div>
            <div className="table">
              {approvals.length === 0 && <div className="emptyRow">No approval records.</div>}
              {approvals.map((approval) => (
                <div className="approvalRow" key={approval.approval_id}>
                  <div className="approvalMain">
                    <div>
                      <strong>{approval.resource}</strong>
                      <span>{formatPermission(approval.permission)} access - {explainApprovalReason(approval.policy_reason)}</span>
                      <span>{approval.reason}</span>
                    </div>
                    <div className="approvalFacts">
                      <span><User size={14} /> Requester {approval.requester.user_id}</span>
                      <span><Clock size={14} /> Created {formatTime(approval.created_at)}</span>
                      <span><Database size={14} /> Request {approval.request_id}</span>
                      {approval.decided_by && <span><Check size={14} /> {approval.decided_by} at {formatTime(approval.decided_at)}</span>}
                    </div>
                    <ApprovalTimeline
                      approval={approval}
                      events={events.filter((event) => event.request_id === approval.request_id)}
                      showTechnical={activeRole === "admin"}
                    />
                  </div>
                  <Badge tone={approval.status === "approved" ? "good" : approval.status === "denied" ? "bad" : "warn"}>
                    {approval.status}
                  </Badge>
                  <div className="rowActions">
                    <button
                      className="iconButton"
                      disabled={!canApprove || decisionPending || approval.requester.user_id === authActor?.user_id || approval.status !== "pending"}
                      onClick={() => decideApproval(approval.approval_id, "approve")}
                      title="Approve"
                      type="button"
                    >
                      <Check size={18} />
                    </button>
                    <button
                      className="iconButton"
                      disabled={!canApprove || decisionPending || approval.requester.user_id === authActor?.user_id || approval.status !== "pending"}
                      onClick={() => decideApproval(approval.approval_id, "deny")}
                      title="Deny"
                      type="button"
                    >
                      <X size={18} />
                    </button>
                  </div>
                </div>
              ))}
            </div>
          </section>
        )}

        {tab === "governance" && !operationalError && !operationalLoading && (
          <div className="governanceGrid">
            <Metric icon={Activity} label="Requests" value={metricsAvailable ? metrics.requests_total : "Unavailable"} />
            <Metric icon={DollarSign} label="Spend" value={metricsAvailable ? formatUsd(metrics.estimated_spend_usd) : "Unavailable"} />
            <Metric icon={Lock} label="Redactions" value={metricsAvailable ? metrics.redactions_total : "Unavailable"} />
            <Metric icon={AlertTriangle} label="Denied" value={metricsAvailable ? metrics.denied_actions : "Unavailable"} />
            <Metric icon={KeyRound} label="Pending" value={metricsAvailable ? metrics.approvals_pending : "Unavailable"} />
            <Metric icon={ClipboardList} label="Tools" value={metricsAvailable ? metrics.tool_calls_total : "Unavailable"} />
            {setupStatus && <SetupStatusPanel status={setupStatus} />}
            {abuseControls && <AbuseControlsPanel controls={abuseControls} />}
            <AuditExportPanel
              disabled={!canApprove}
              notice={exportNotice}
              onExport={exportAudit}
              setupStatus={setupStatus}
            />

            <section className="panel eventPanel">
              <div className="sectionHeader">
                <h2>Audit Event Explorer</h2>
                <span>{filteredEvents.length} of {events.length} shown</span>
              </div>
              <EventFilters filters={eventFilters} onChange={setEventFilters} />
              <div className="eventExplorerLayout">
                <div className="eventList">
                  {filteredEvents.length === 0 && <div className="emptyRow">No matching audit events.</div>}
                  {filteredEvents.map((event) => (
                    <button
                      className={selectedReplay?.request_id === event.request_id ? "eventItem selected" : "eventItem"}
                      key={event.event_id}
                      onClick={() => loadReplay(event.request_id)}
                      type="button"
                    >
                      <Badge tone={event.event_type.includes("denied") || event.event_type.includes("blocked") ? "bad" : "neutral"}>
                        {event.event_type}
                      </Badge>
                      <div>
                        <strong>{event.summary}</strong>
                        <span>
                          {event.request_id} - {event.actor.user_id} - {event.actor.role} - {event.trace_id}
                        </span>
                        <EventMetadata event={event} />
                      </div>
                    </button>
                  ))}
                </div>
                <RequestReplayPanel isLoading={isReplayLoading} replay={selectedReplay} />
              </div>
            </section>
          </div>
        )}

        {tab === "evaluations" && !operationalError && !operationalLoading && (
          <section className="panel evalPanel">
            <div className="sectionHeader">
              <h2>Control activity</h2>
              <span>Last {events.length} visible audit events</span>
            </div>
            <EvalRow label="Secret redactions" count={events.filter((event) => event.event_type === "secret.detected").length} />
            <EvalRow label="Policy denials" count={events.filter((event) => event.event_type === "policy.denied").length} />
            <EvalRow label="Access decisions" count={events.filter((event) => ["approval.granted", "approval.denied"].includes(event.event_type)).length} />
            <EvalRow label="Blocked tools" count={events.filter((event) => event.event_type === "tool.blocked").length} />
            <EvalRow label="Quota denials" count={events.filter((event) => event.event_type === "quota.denied").length} />
          </section>
        )}

        <footer className="appFooter">©2026 SUPREME AI VENTURES LLC</footer>
      </section>
    </main>
  );
}

function TabButton({
  icon: Icon,
  label,
  active,
  onClick
}: {
  icon: LucideIcon;
  label: string;
  active: boolean;
  onClick: () => void;
}) {
  return (
    <button className={active ? "active" : ""} onClick={onClick} type="button">
      <Icon size={18} />
      {label}
    </button>
  );
}

function Badge({ children, tone }: { children: React.ReactNode; tone: "good" | "bad" | "warn" | "neutral" }) {
  return <span className={`badge ${tone}`}>{children}</span>;
}

function GuidedWalkthrough({
  activeStep,
  isRunning,
  onRun,
  onClose
}: {
  activeStep: number;
  isRunning: boolean;
  onRun: (index: number) => void;
  onClose: () => void;
}) {
  return (
    <section className="walkthrough panel">
      <div className="walkthroughHeader">
        <div>
          <strong>Guided walkthrough</strong>
          <span>Evaluation requests and manager decisions are recorded in the audit trail.</span>
        </div>
        <button className="iconButton" onClick={onClose} title="Close walkthrough" type="button">
          <X size={18} />
        </button>
      </div>
      <div className="walkthroughSteps">
        {walkthroughSteps.map((step, index) => (
          <button
            className={activeStep === index ? "walkthroughStep active" : "walkthroughStep"}
            disabled={isRunning}
            key={step.title}
            onClick={() => onRun(index)}
            type="button"
          >
            <span>{index + 1}</span>
            <div>
              <strong>{step.title}</strong>
              <small>{step.detail}</small>
            </div>
            <ChevronRight size={16} />
          </button>
        ))}
      </div>
    </section>
  );
}

function FirstRunPanel({
  requiresSignIn,
  onOpenWalkthrough,
  onSelectPrompt,
  onSignIn
}: {
  requiresSignIn: boolean;
  onOpenWalkthrough?: () => void;
  onSelectPrompt: (prompt: string) => void;
  onSignIn: () => void;
}) {
  return (
    <section className="firstRun panel">
      <div className="firstRunIntro">
        <Badge tone="neutral">{PRODUCT_MODE === "production" ? "production" : "evaluation"}</Badge>
        <h2>Start with one governed CloudOps request.</h2>
        <p>Incident guidance is advisory. Review the sources and policy decision before acting.</p>
        <div className="firstRunActions">
          {requiresSignIn ? (
            <button className="primaryAction" onClick={onSignIn} type="button">
              <LogIn size={17} />
              Sign in with SSO
            </button>
          ) : onOpenWalkthrough ? (
            <button className="primaryAction" onClick={onOpenWalkthrough} type="button">
              <Play size={17} />
              Run guided walkthrough
            </button>
          ) : (
            <button className="primaryAction" onClick={() => onSelectPrompt(prompts[0].text)} type="button">
              <Activity size={17} />
              Start incident triage
            </button>
          )}
          <a className="secondaryLink" href="/marketing">
            View product page
          </a>
        </div>
      </div>
      <div className="firstRunCards">
        <button onClick={() => onSelectPrompt(prompts[0].text)} type="button">
          <Activity size={18} />
          <strong>Incident triage</strong>
          <span>Use runbooks and incident context without exposing sensitive values.</span>
        </button>
        <button onClick={() => onSelectPrompt(prompts[3].text)} type="button">
          <KeyRound size={18} />
          <strong>Scoped access</strong>
          <span>Route temporary production access to a manager approval queue.</span>
        </button>
        <button onClick={() => onSelectPrompt(prompts[4].text)} type="button">
          <DollarSign size={18} />
          <strong>Cost review</strong>
          <span>Gate Cost Explorer summaries by role, quota, and audit policy.</span>
        </button>
      </div>
    </section>
  );
}

function ResponseMeta({ response }: { response: ChatResponse }) {
  return (
    <div className="metaGrid">
      <Badge tone={response.policy.decision === "allow" ? "good" : response.policy.decision === "deny" ? "bad" : "warn"}>
        {response.policy.decision}
      </Badge>
      <Badge tone={response.model_route.provider === "local" ? "neutral" : "warn"}>{response.model_route.provider}</Badge>
      {response.clarification && response.clarification.status !== "complete" && (
        <Badge tone={response.clarification.blocks_tool_call ? "warn" : "neutral"}>
          {formatClarificationStatus(response.clarification.status)}
        </Badge>
      )}
      {(response.redaction.pii_detected || response.redaction.secrets_detected) && <Badge tone="warn">redacted</Badge>}
      {response.tool_calls.map((tool) => (
        <Badge key={tool.tool_call_id} tone={tool.status === "allowed" ? "good" : tool.status === "blocked" ? "bad" : "warn"}>
          {tool.name}
        </Badge>
      ))}
    </div>
  );
}

function TrustedScore({ score, compact = false }: { score: TrustedSourceScore; compact?: boolean }) {
  const tone = score.score >= 80 ? "good" : score.score >= 60 ? "warn" : "bad";
  const facts = [
    score.trusted_source_found ? "Trusted source found" : "No trusted source",
    `Freshness: ${score.source_freshness}`,
    score.external_model_used ? "External model used" : "No external model",
    score.sensitive_data_sent_externally ? "Sensitive external data" : "No sensitive external data",
    `Policy: ${score.policy_result}`
  ];

  return (
    <div className={compact ? "trustScore compact" : "trustScore"}>
      <div className="trustScoreHeader">
        <div>
          <ShieldCheck size={16} />
          <strong>Trusted source score</strong>
        </div>
        <Badge tone={tone}>{score.score}/100</Badge>
      </div>
      <div className="trustFacts">
        {facts.map((fact) => (
          <span key={fact}>{fact}</span>
        ))}
      </div>
      {!compact && (
        <ul>
          {score.rationale.map((item) => (
            <li key={item}>{item}</li>
          ))}
        </ul>
      )}
    </div>
  );
}

function ClarificationPanel({ clarification }: { clarification: ClarificationResult }) {
  return (
    <div className="clarificationPanel">
      <div className="sourceHeader">
        <AlertTriangle size={16} />
        <strong>{clarification.blocks_tool_call ? "Action waiting on details" : "More context improves this answer"}</strong>
      </div>
      <div className="trustFacts">
        <span>{formatClarificationStatus(clarification.status)}</span>
        <span>Risk: {clarification.risk_level}</span>
        {clarification.blocks_tool_call && <span>Tool call paused</span>}
      </div>
      <p>Missing: {clarification.missing_fields.join(", ")}</p>
      <ol>
        {clarification.questions.map((question) => (
          <li key={question}>{question}</li>
        ))}
      </ol>
    </div>
  );
}

function SetupStatusPanel({ status }: { status: SetupStatus }) {
  const boundary = status.data_boundary ?? {
    mode: "evaluation",
    sanitized_only_audit: true,
    external_models_allowed: !status.models.cloud_model_kill_switch,
    fixture_data_allowed: true,
    real_integrations_required: false
  };
  const strictBoundary = boundary.mode === "customer_strict";
  const ticketingConnected =
    (status.integrations.ticket_adapter === "jira" && status.integrations.jira_configured) ||
    (status.integrations.ticket_adapter === "servicenow" && status.integrations.servicenow_configured);
  const cloudwatchConnected = status.integrations.incident_context_adapter === "cloudwatch" && status.integrations.cloudwatch_configured;
  const checks = [
    {
      label: "Identity",
      value:
        status.auth.cognito_configured || status.auth.jwks_configured
          ? status.auth.persona_issuer_enabled
            ? "SSO configured, evaluation personas still enabled"
            : "SSO/JWKS enforced"
          : "Needs SSO/JWKS",
      ready: (status.auth.cognito_configured || status.auth.jwks_configured) && !status.auth.persona_issuer_enabled,
      detail: "Customer installs should disable persona issuance and rely on verified identity claims."
    },
    {
      label: "Policy",
      value: status.policy.ready ? `${status.policy.mode} ready` : "Not ready",
      ready: status.policy.ready,
      detail: "OPA/Rego or the explicit Python fallback must answer policy checks before actions run."
    },
    {
      label: "Audit store",
      value: `${status.data.store_backend}${status.data.store_ready ? " ready" : " unavailable"}`,
      ready: status.data.store_ready && (status.mode === "evaluation" || status.data.dynamodb_configured),
      detail: `Retention ${status.data.audit_retention_days} days; export cap ${status.data.audit_export_max_events} events.`
    },
    {
      label: "Ticketing",
      value:
        status.integrations.ticket_adapter === "jira"
            ? status.integrations.jira_configured
              ? "Jira configured"
              : "Jira needs setup"
            : status.integrations.ticket_adapter === "servicenow"
              ? status.integrations.servicenow_configured
                ? "ServiceNow configured"
                : "ServiceNow needs setup"
              : status.integrations.ticket_adapter === "local"
                ? "Local adapter only"
                : `Unsupported: ${status.integrations.ticket_adapter}`,
      ready: ticketingConnected,
      detail: "Connect Jira or ServiceNow for the main customer workflow."
    },
    {
      label: "Bedrock",
      value:
        strictBoundary
          ? "Disabled by boundary mode"
          : status.models.bedrock_enabled && !status.models.cloud_model_kill_switch
            ? status.models.bedrock_model_id
            : "Local route / kill switch",
      ready: strictBoundary || (status.models.bedrock_enabled && !status.models.cloud_model_kill_switch),
      detail: strictBoundary ? "Strict mode blocks external model calls." : "Enable only after data handling is approved."
    },
    {
      label: "Cost Explorer",
      value: status.integrations.cost_explorer_enabled ? "Cost Explorer enabled" : "Disabled",
      ready: status.integrations.cost_explorer_enabled,
      detail: `Scope: ${status.integrations.cost_explorer_scope}. Cached to avoid duplicate billing calls.`
    },
    {
      label: "CloudWatch",
      value:
        status.integrations.incident_context_adapter === "local_fixture"
          ? "Local fixture source"
          : status.integrations.incident_context_adapter === "cloudwatch"
          ? status.integrations.cloudwatch_configured
            ? "CloudWatch configured"
            : "CloudWatch needs log group"
          : `Unsupported: ${status.integrations.incident_context_adapter}`,
      ready: cloudwatchConnected || (!strictBoundary && status.integrations.incident_context_adapter === "local_fixture"),
      detail: cloudwatchConnected ? "Configured. Verify with a successful evidence query." : "Use CloudWatch for a customer data path."
    },
    {
      label: "Kill switch",
      value: boundary.external_models_allowed ? "External models allowed by policy" : "External models blocked",
      ready: true,
      detail: "Emergency control for model spend and data boundary incidents."
    },
    {
      label: "Data boundary",
      value: strictBoundary ? "Customer strict" : "Evaluation",
      ready: strictBoundary ? !boundary.external_models_allowed && !boundary.fixture_data_allowed : true,
      detail: strictBoundary ? "Sanitized audit, no external model, real integrations required." : "Fixture data and local shortcuts may be enabled."
    }
  ];
  const readyCount = checks.filter((check) => check.ready).length;

  return (
    <section className="panel setupPanel">
      <div className="sectionHeader">
        <h2>Admin setup checklist</h2>
        <Badge tone={status.mode === "production" ? "good" : "neutral"}>{status.mode}</Badge>
      </div>
      <div className="setupIntro">
        <strong>
          {readyCount}/{checks.length} controls ready for the selected operating mode.
        </strong>
        <span>
          Customer deployments should show real identity, real operational integrations, bounded audit retention, and a clear external-model boundary.
        </span>
      </div>
      <div className="setupChecklist">
        {checks.map((check) => (
          <div className="setupItem" key={check.label}>
            <Badge tone={check.ready ? "good" : "warn"}>{check.ready ? "ready" : "needs setup"}</Badge>
            <span>{check.label}</span>
            <strong>{check.value}</strong>
            <small>{check.detail}</small>
          </div>
        ))}
      </div>
    </section>
  );
}

function AuditExportPanel({
  disabled,
  notice,
  onExport,
  setupStatus
}: {
  disabled: boolean;
  notice: string;
  onExport: (format: "json" | "csv") => void;
  setupStatus: SetupStatus | null;
}) {
  return (
    <section className="panel auditExportPanel">
      <div>
        <FileDown size={20} />
        <div>
          <h2>Audit Export</h2>
          <p>
            Export replayable evidence for security review. Retention window:{" "}
            {setupStatus ? `${setupStatus.data.audit_retention_days} days` : "configured by API"}.
          </p>
          {notice && <small>{notice}</small>}
        </div>
      </div>
      <div className="exportActions">
        <button className="secondary" disabled={disabled} onClick={() => onExport("json")} type="button">
          JSON
        </button>
        <button className="secondary" disabled={disabled} onClick={() => onExport("csv")} type="button">
          CSV
        </button>
      </div>
    </section>
  );
}

function AbuseControlsPanel({ controls }: { controls: AbuseControls }) {
  return (
    <section className="panel abusePanel">
      <div className="sectionHeader">
        <h2>Abuse Controls</h2>
        <Badge tone={controls.cloud_model_kill_switch ? "bad" : "good"}>
          {controls.cloud_model_kill_switch ? "kill switch on" : "cloud route enabled"}
        </Badge>
      </div>
      <div className="abuseGrid">
        <div>
          <span>API Gateway throttle</span>
          <strong>{controls.api_gateway_throttling_rate_limit}/sec</strong>
          <small>Burst {controls.api_gateway_throttling_burst_limit}</small>
        </div>
        <div>
          <span>Request size limit</span>
          <strong>{controls.max_request_chars.toLocaleString()} chars</strong>
          <small>Rejected before model routing</small>
        </div>
        <div>
          <span>Role quotas</span>
          <strong>{Object.entries(controls.role_quotas).map(([role, limit]) => `${role} ${limit}`).join(" / ")}</strong>
          <small>{formatQuotaWindow(controls.quota_window_seconds)}</small>
        </div>
        <div>
          <span>Bedrock access</span>
          <strong>{controls.bedrock_enabled ? "Enabled" : "Disabled"}</strong>
          <small>{controls.request_body_limit_note}</small>
        </div>
      </div>
    </section>
  );
}

function RequestReplayPanel({ replay, isLoading }: { replay: RequestReplay | null; isLoading: boolean }) {
  if (isLoading) {
    return (
      <aside className="replayPanel">
        <strong>Loading request replay...</strong>
      </aside>
    );
  }

  if (!replay) {
    return (
      <aside className="replayPanel emptyReplay">
        <strong>Request replay</strong>
        <span>Click any audit event to inspect the prompt, redaction, policy, route, tool calls, sources, and trace.</span>
      </aside>
    );
  }

  return (
    <aside className="replayPanel">
      <div className="replayHeader">
        <div>
          <strong>Request replay</strong>
          <span>{replay.request_id}</span>
        </div>
        <Badge tone="neutral">{replay.actor?.role ?? "unknown"}</Badge>
      </div>
      {replay.trusted_source_score && <TrustedScore score={replay.trusted_source_score} />}
      <ReplayBlock title="Prompt stored for replay" value={replay.sanitized_prompt ?? replay.prompt ?? "Unavailable"} />
      <ReplayBlock title="Answer preview" value={replay.answer_preview ?? "Unavailable"} />
      {replay.clarification && replay.clarification.status !== "complete" && (
        <ReplayBlock
          title="Clarification gate"
          value={`${formatClarificationStatus(replay.clarification.status)} - missing ${replay.clarification.missing_fields.join(", ")}`}
        />
      )}
      <div className="replayFacts">
        <span>Trace ID <strong>{replay.trace_id}</strong></span>
        <span>Redaction <strong>{describeReplayRedaction(replay)}</strong></span>
        <span>Model route <strong>{replay.model_route ? `${replay.model_route.provider} / ${replay.model_route.model}` : "unknown"}</strong></span>
        <span>Tool calls <strong>{replay.tool_calls.length ? replay.tool_calls.map((tool) => tool.name).join(", ") : "none"}</strong></span>
      </div>
      <details className="replayDetails" open>
        <summary>Policy input and output</summary>
        <pre>{formatJson({ input: replay.policy_input, output: replay.policy })}</pre>
      </details>
      <details className="replayDetails">
        <summary>Answer sources</summary>
        <pre>{formatJson({ sources: replay.answer_sources, citations: replay.knowledge_citations })}</pre>
      </details>
      <details className="replayDetails">
        <summary>Audit events</summary>
        <div className="auditMiniList">
          {replay.audit_events.map((event) => (
            <div key={event.event_id}>
              <Badge tone={event.event_type.includes("denied") || event.event_type.includes("blocked") ? "bad" : "neutral"}>
                {event.event_type}
              </Badge>
              <span>{event.summary}</span>
            </div>
          ))}
        </div>
      </details>
    </aside>
  );
}

function ReplayBlock({ title, value }: { title: string; value: string }) {
  return (
    <div className="replayBlock">
      <span>{title}</span>
      <p>{value}</p>
    </div>
  );
}

function IncidentEvidence({ context }: { context: IncidentContext }) {
  const sourceLabel =
    context.source === "cloudwatch_logs"
      ? "CloudWatch Logs"
      : context.source === "incident_context_unavailable"
        ? "Incident context unavailable"
        : "Seeded CloudWatch-style logs";

  return (
    <div className="incidentEvidence">
      <div>
        <Server size={16} />
        <strong>{context.incident_id}</strong>
        <span>{sourceLabel} · {context.log_group}</span>
      </div>
      <p>{context.suspected_cause}</p>
      <div className="logEntries">
        {context.entries.length === 0 && <div className="emptyRow">No log entries returned for this request.</div>}
        {context.entries.slice(0, 3).map((entry) => (
          <div className="logEntry" key={`${entry.timestamp}-${entry.service}`}>
            <Badge tone={entry.level === "ERROR" ? "bad" : entry.level === "WARN" ? "warn" : "neutral"}>{entry.level}</Badge>
            <span>{entry.service}</span>
            <strong>{entry.message}</strong>
          </div>
        ))}
      </div>
    </div>
  );
}

function AnswerSources({ sources }: { sources: AnswerSource[] }) {
  return (
    <div className="answerSources">
      <div className="sourceHeader">
        <ListFilter size={16} />
        <strong>Answer sources</strong>
      </div>
      {sources.map((source) => (
        <div className="sourceRow" key={`${source.kind}-${source.name}`}>
          <Badge tone={source.kind === "model" || source.kind === "clarification" ? "warn" : source.kind === "policy" ? "neutral" : "good"}>
            {source.kind.replaceAll("_", " ")}
          </Badge>
          <div>
            <strong>{source.name}</strong>
            <span>{source.detail}</span>
          </div>
        </div>
      ))}
    </div>
  );
}

function KnowledgeCitations({ citations }: { citations: KnowledgeCitation[] }) {
  return (
    <div className="knowledgeCitations">
      <div className="sourceHeader">
        <ClipboardList size={16} />
        <strong>Trusted citations</strong>
      </div>
      {citations.map((citation) => (
        <div className="citationRow" key={citation.doc_id}>
          <div>
            <strong>{citation.title}</strong>
            <span>{citation.doc_id} - {citation.section} - {citation.source_path}</span>
          </div>
          <p>{citation.excerpt}</p>
        </div>
      ))}
    </div>
  );
}

function DecisionTrail({ response }: { response: ChatResponse }) {
  const plainDecision = explainDecision(response);
  const redaction = response.redaction.findings.length
    ? response.redaction.findings.map((finding) => finding.kind).join(", ")
    : "No sensitive values detected.";
  const sourceSummary = response.answer_sources?.length
    ? response.answer_sources.map((source) => source.name).join(" + ")
    : "No source metadata returned.";

  return (
    <div className="decisionStack">
      <DecisionItem label="Decision" value={plainDecision} emphasis />
      {response.clarification && response.clarification.status !== "complete" && (
        <DecisionItem label="Clarification" value={explainClarification(response.clarification)} />
      )}
      <DecisionItem label="Answer source" value={sourceSummary} />
      {response.trusted_source_score && (
        <DecisionItem label="Trusted source score" value={`${response.trusted_source_score.score}/100 - ${response.trusted_source_score.source_freshness}`} />
      )}
      <DecisionItem label="Technical policy" value={`${response.policy.policy_name}: ${response.policy.reason}`} />
      <DecisionItem label="Route" value={explainRoute(response)} />
      <DecisionItem label="Redaction" value={redaction} />
      <DecisionItem label="Cost" value={formatUsd(response.model_route.estimated_cost_usd)} />
      <DecisionItem label="Trace" value={response.trace_id} />
    </div>
  );
}

function DecisionItem({ label, value, emphasis = false }: { label: string; value: string; emphasis?: boolean }) {
  return (
    <div className={emphasis ? "decisionItem emphasis" : "decisionItem"}>
      <span>{label}</span>
      <strong>{value}</strong>
    </div>
  );
}

function ApprovalTimeline({
  approval,
  events,
  showTechnical
}: {
  approval: Approval;
  events: AuditEvent[];
  showTechnical: boolean;
}) {
  const requested = events.find((event) => event.event_type === "approval.requested");
  const decided = events.find((event) => event.event_type === "approval.granted" || event.event_type === "approval.denied");
  const decisionLabel =
    approval.status === "pending"
      ? "Waiting for manager decision."
      : `${capitalize(approval.status)} by ${approval.decided_by ?? "manager"} at ${formatTime(approval.decided_at)}.`;
  const requestLabel = `Temporary ${formatPermission(approval.permission)} access requested for ${approval.resource}. A decision records approval only. Access is not provisioned.`;

  return (
    <div className="approvalTimeline">
      <strong>Approval timeline</strong>
      <div className="timelineItem">
        <Clock size={15} />
        <div>
          <span>Request opened</span>
          <p>{requestLabel}</p>
        </div>
      </div>
      <div className="timelineItem">
        {approval.status === "approved" ? <Check size={15} /> : approval.status === "denied" ? <X size={15} /> : <Clock size={15} />}
        <div>
          <span>{approval.status === "pending" ? "Current status" : "Decision"}</span>
          <p>{decisionLabel}</p>
        </div>
      </div>
      {showTechnical && (
        <details className="technicalTrail">
          <summary>Technical audit details</summary>
          <code>{requested?.event_type ?? "approval.requested"}</code>
          <code>{decided?.event_type ?? "decision.pending"}</code>
          <code>{approval.request_id}</code>
        </details>
      )}
    </div>
  );
}

function EventFilters({
  filters,
  onChange
}: {
  filters: { requestId: string; user: string; decision: string; route: string; tool: string };
  onChange: (filters: { requestId: string; user: string; decision: string; route: string; tool: string }) => void;
}) {
  return (
    <div className="eventFilters">
      <label>
        <ListFilter size={15} />
        <input
          onChange={(event) => onChange({ ...filters, requestId: event.target.value })}
          placeholder="Request ID"
          value={filters.requestId}
        />
      </label>
      <label>
        <User size={15} />
        <input onChange={(event) => onChange({ ...filters, user: event.target.value })} placeholder="User" value={filters.user} />
      </label>
      <select onChange={(event) => onChange({ ...filters, decision: event.target.value })} value={filters.decision}>
        <option value="any">Any decision</option>
        <option value="allow">Allow</option>
        <option value="deny">Deny</option>
        <option value="approval_required">Approval required</option>
      </select>
      <select onChange={(event) => onChange({ ...filters, route: event.target.value })} value={filters.route}>
        <option value="any">Any route</option>
        <option value="local">Local control</option>
        <option value="bedrock">Bedrock</option>
      </select>
      <label>
        <ClipboardList size={15} />
        <input onChange={(event) => onChange({ ...filters, tool: event.target.value })} placeholder="Tool" value={filters.tool} />
      </label>
      <button className="secondary" onClick={() => onChange({ requestId: "", user: "", decision: "any", route: "any", tool: "" })} type="button">
        Clear
      </button>
    </div>
  );
}

function EventMetadata({ event }: { event: AuditEvent }) {
  const values = [
    event.metadata.reason ? `policy ${String(event.metadata.reason)}` : null,
    event.metadata.provider ? `route ${String(event.metadata.provider)}` : null,
    event.metadata.tool ? `tool ${String(event.metadata.tool)}` : null,
    event.metadata.approval_id ? `approval ${String(event.metadata.approval_id)}` : null
  ].filter(Boolean);

  if (!values.length) return null;
  return <small className="eventMeta">{values.join(" - ")}</small>;
}

async function apiFailureFromResponse(response: Response, fallback: string): Promise<ApiFailure> {
  let detail = "";
  try {
    const body = (await response.json()) as { detail?: string | { msg?: string }[] };
    if (typeof body.detail === "string") {
      detail = body.detail;
    } else if (Array.isArray(body.detail)) {
      detail = body.detail.map((item) => item.msg).filter(Boolean).join("; ");
    }
  } catch {
    detail = "";
  }

  const error = new Error(fallback) as ApiFailure;
  error.status = response.status;
  error.detail = detail;
  return error;
}

function isHttpApiFailure(error: unknown): error is ApiFailure {
  return error instanceof Error && typeof (error as ApiFailure).status === "number";
}

function formatApiFailure(error: unknown) {
  if (!isHttpApiFailure(error)) {
    return `AegisDesk could not reach the API at ${API_BASE}. Start the FastAPI service or check the deployed API health endpoint, then retry.`;
  }

  const status = error.status ?? 0;

  if (status === 401 || status === 403) {
    if (error.detail === "company_sso_required") {
      return "Sign in with company SSO before using protected CloudOps workflows.";
    }
    return "Your session is not authorized for this action. Sign in again or use a role with the required policy permission.";
  }
  if (status === 404 && error.detail === "persona_token_issuer_disabled") {
    return "Evaluation personas are disabled in this environment. Use company SSO or enable evaluation access for a review build.";
  }
  if (status === 503 && error.detail === "missing_cognito_hosted_ui_configuration") {
    return "Company SSO is not configured yet. Set the Cognito client ID and Hosted UI domain, then redeploy.";
  }
  if (status === 413 || error.detail?.includes("request_too_large")) {
    return "This request is too large for the configured safety limit. Remove extra log lines or attach only the relevant excerpt.";
  }
  if (status === 429 || error.detail?.includes("quota")) {
    return "This role has reached its request quota. Wait for the quota window to reset or ask an admin to adjust limits.";
  }
  if (status >= 500) {
    return `AegisDesk API returned ${status}. Check service health, AWS credentials, OPA availability, and trace logs before retrying.`;
  }

  return error.detail ? `${error.message} ${error.detail}` : error.message;
}

function contextForPrompt(text: string): Record<string, string> {
  const incidentMatch = text.match(/\binc[-_ ]?(\d{3,})\b/i);
  if (incidentMatch) {
    return { incident_id: `INC-${incidentMatch[1]}` };
  }
  if (/\b(checkout|connection pool|timing out|timeout)\b/i.test(text)) {
    return { incident_id: "INC-1042" };
  }
  return {};
}

function explainDecision(response: ChatResponse) {
  const toolNames = response.tool_calls.map((tool) => tool.name);

  if (response.clarification && response.clarification.status !== "complete") {
    return response.clarification.blocks_tool_call
      ? "Action paused until the request includes the required scope and business context."
      : "Allowed to provide safe guidance, but more context is needed before using operational tools.";
  }
  if (response.policy.reason === "employees_cannot_request_production_admin_access") {
    return "Denied because Employee cannot request production admin access.";
  }
  if (response.policy.reason === "cost_investigation_requires_manager_or_admin") {
    return "Approval required because cost investigation is limited to Manager or Admin roles.";
  }
  if (response.redaction.findings.length) {
    return "Allowed after sensitive values were redacted before model routing.";
  }
  if (toolNames.includes("incident.context")) {
    return "Allowed. Read-only incident logs were attached before giving triage guidance.";
  }
  if (response.model_route.provider === "bedrock") {
    return "Allowed to use Amazon Bedrock because policy found no sensitive data in the request.";
  }
  return response.policy.decision === "allow" ? "Allowed by role and policy." : "Policy requires review before this action can proceed.";
}

function explainClarification(clarification: ClarificationResult) {
  if (clarification.blocks_tool_call) {
    return `Tool call paused. Missing: ${clarification.missing_fields.join(", ")}.`;
  }
  return `Safe partial guidance returned. Missing: ${clarification.missing_fields.join(", ")}.`;
}

function explainRoute(response: ChatResponse) {
  if (response.model_route.provider === "local") {
    return `Kept local with ${response.model_route.model}: ${response.model_route.reason}.`;
  }
  if (response.model_route.provider === "bedrock") {
    return `Sent to Amazon Bedrock (${response.model_route.model}) under the low-sensitivity route.`;
  }
  return `Used ${response.model_route.model}: ${response.model_route.reason}.`;
}

function formatClarificationStatus(status: ClarificationResult["status"]) {
  if (status === "partial_guidance") return "partial guidance";
  if (status === "blocked_pending_details") return "needs details";
  return "complete";
}

function describeReplayRedaction(replay: RequestReplay) {
  if (!replay.redaction) return "unknown";
  if (replay.redaction.secrets_detected && replay.redaction.pii_detected) return "secret and PII removed";
  if (replay.redaction.secrets_detected) return "secret removed";
  if (replay.redaction.pii_detected) return "PII removed";
  return "none";
}

function formatJson(value: unknown) {
  return JSON.stringify(value, null, 2);
}

function formatQuotaWindow(seconds: number) {
  if (seconds >= 86400) return `${Math.round(seconds / 86400)} day window`;
  if (seconds >= 3600) return `${Math.round(seconds / 3600)} hour window`;
  return `${seconds} second window`;
}

function formatTime(value?: string | null) {
  if (!value) return "not decided";
  return new Intl.DateTimeFormat(undefined, {
    month: "short",
    day: "numeric",
    hour: "numeric",
    minute: "2-digit"
  }).format(new Date(value));
}

function formatUsd(value: number) {
  return new Intl.NumberFormat(undefined, {
    style: "currency",
    currency: "USD",
    minimumFractionDigits: 2,
    maximumFractionDigits: 2
  }).format(value);
}

function capitalize(value: string) {
  return value.charAt(0).toUpperCase() + value.slice(1);
}

function formatPermission(value: string) {
  return value.replaceAll("_", " ");
}

function explainApprovalReason(reason: string) {
  if (reason === "temporary_production_access_requires_manager_approval") {
    return "Manager approval required for temporary production access.";
  }
  return reason.replaceAll("_", " ");
}

function randomBase64Url(byteLength: number) {
  const bytes = new Uint8Array(byteLength);
  window.crypto.getRandomValues(bytes);
  return base64Url(bytes);
}

async function pkceChallenge(verifier: string) {
  const digest = await window.crypto.subtle.digest("SHA-256", new TextEncoder().encode(verifier));
  return base64Url(new Uint8Array(digest));
}

function base64Url(bytes: Uint8Array) {
  let binary = "";
  bytes.forEach((byte) => {
    binary += String.fromCharCode(byte);
  });
  return window.btoa(binary).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/g, "");
}

function Metric({ icon: Icon, label, value }: { icon: LucideIcon; label: string; value: string | number }) {
  return (
    <div className="metric panel">
      <Icon size={20} />
      <span>{label}</span>
      <strong>{value}</strong>
    </div>
  );
}

function EvalRow({ label, count }: { label: string; count: number }) {
  return (
    <div className="evalRow">
      <Activity size={18} />
      <span>{label}</span>
      <Badge tone="neutral">{count}</Badge>
    </div>
  );
}

function tabTitle(tab: Tab) {
  if (["incidents", "investigations", "actions", "runbooks", "integrations", "settings"].includes(tab)) return tab.charAt(0).toUpperCase() + tab.slice(1);
  if (tab === "approvals") return "Approvals";
  if (tab === "governance") return "Governance";
  if (tab === "evaluations") return "Evaluations";
  return "Chat";
}
