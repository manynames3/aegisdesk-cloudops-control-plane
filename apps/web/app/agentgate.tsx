"use client";

import { useCallback, useEffect, useState } from "react";
import { ArrowLeft, Check, FileKey2, History, RefreshCw, ShieldCheck, X } from "lucide-react";
import styles from "./agentgate.module.css";

type Review = {
  request_id: string;
  version: number;
  binding: string;
  expires: number;
  status: string;
  requester: string;
  requester_label?: string;
  team: string;
  review: {
    review_id: string;
    revision: number;
    environment: string;
    completed_at: number;
    counts: Record<string, number>;
    findings: { rule: string; severity: string; resource: string }[];
    decision: string;
    risk: string;
  };
  report: { net_resources: number; resources_destroyed: number } | null;
};
type Event = {
  id: string;
  request_id: string;
  trace_id: string;
  at: number;
  tool: string;
  reason: string;
  outcome: string;
  subject: string;
  client: string;
  elapsed_ms: number;
  policy: string;
  environment: string | null;
};
type Page = { events: Event[]; next_cursor: string | null };

type Health = {
  series: number[];
  calls: number;
  blocked: number;
  peak_ms: number;
  throttled: number;
  alerts: string[];
  updated: number;
};

function Activity({request}: {request: (path: string) => Promise<Health>}) {
  const [data, setData] = useState<Health | null>();
  useEffect(() => {
    let active = true;
    let timer: ReturnType<typeof setTimeout>;
    async function update() {
      const result = await request("health").catch(() => null);
      if (!active) return;
      setData(result);
      timer = setTimeout(update, 15000);
    }
    void update();
    return () => {active = false; clearTimeout(timer);};
  }, [request]);
  if (data === undefined) return <p role="status">Loading gateway activity…</p>;
  if (!data) return <p role="alert">Gateway activity unavailable. Retrying in 15 seconds.</p>;
  const max = Math.max(...data.series, 1);
  return <section aria-label="Gateway activity" className={styles.activity}>
    <header><h3>Gateway activity · Last 15 minutes</h3>
      <small>All visible requests · {new Date(data.updated * 1000).toLocaleTimeString()}</small>
    </header>
    <div>
      <dl className={styles.counts}>
        <div><dt>Calls</dt><dd>{data.calls}</dd></div>
        <div><dt>Blocked</dt><dd>{data.blocked}</dd></div>
        <div><dt>Throttled</dt><dd>{data.throttled}</dd></div>
        <div><dt>Peak latency</dt><dd>{data.peak_ms} ms</dd></div>
      </dl>
      <div className={styles.bars} role="img" aria-label={"Calls per minute, oldest first. " + data.series.join(", ")}>
        {data.series.map((n,i) => <span key={i} title={n+" calls"} style={{height: Math.max(5, n*100/max)+"%", opacity:n?1:0.25}}/>)}
      </div>
    </div>
    {data.alerts.map(alert => <p role="alert" key={alert}>{alert}</p>)}
  </section>;
}

const labels: Record<string, string> = {
  "SEC-SG-001": "Public ingress on a sensitive port",
  "SEC-IAM-001": "Broad IAM permissions",
  "SEC-RDS-001": "Public database access",
  "SEC-RDS-002": "Database storage encryption",
  "SEC-SECRET-001": "Sensitive values redacted",
  "REL-STATEFUL-001": "Stateful resource change",
  "REL-RDS-001": "Database reliability",
  "GOV-TAG-002": "Tag policy",
  "COST-RDS-001": "Multi-AZ database cost"
};
const severityOrder = ["critical","high","medium","low","info"];
const date = (seconds: number) => new Date(seconds * 1000).toLocaleString();
type Props = { api: string; token: string | null; onLogin: (token: string) => Promise<void> };

export function AgentGate({api, token, onLogin}: Props) {
  const [queue, setQueue] = useState<Review[]>([]);
  const [cursor,setCursor] = useState<string | null>(null);
  const [selected, select] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [trace, setTrace] = useState<Page | null>(null);
  const [query, setQuery] = useState({ request_id: "", to_utc: 0 });
  const request = useCallback(async (path: string, body?: object) => {
    const response = await fetch(api + "/agentgate/" + path, {
      method: body ? "POST" : "GET", cache:"no-store", signal: AbortSignal.timeout(10000),
      headers: {Authorization: "Bearer " + token, "Content-Type": "application/json"},
      body: body ? JSON.stringify(body) : undefined
    });
    if (!response.ok) throw new Error(String(response.status));
    if (path.startsWith("requests") && !body) setCursor(response.headers.get("X-Next-Cursor"));
    return response.json();
  }, [api, token]);

  const refresh = useCallback(async () => {
    setBusy(true);
    setError("");
    try { setQueue(await request("requests")); }
    catch { setError("Review queue unavailable. Check your session and the policy service, then refresh."); setQueue([]); }
    finally { setBusy(false); }
  }, [request]);
  useEffect(() => { if (token) void refresh(); }, [token, refresh]);

  async function more() {
    setBusy(true);
    setError("");
    try {
      const rows: Review[] = await request("requests?after="+encodeURIComponent(cursor!));
      setQueue(old => [...old,...rows.filter(row=>!old.some(r=>r.request_id===row.request_id))]);
    } catch {setError("Could not load more requests. Refresh the queue to retry.");}
    finally {setBusy(false);}
  }
  const item = queue.find(row => row.request_id === selected) ?? queue[0];
  async function decide(action: "approve" | "reject" | "simulate" | "withdraw") {
    setBusy(true);
    setError("");
    try {
      const simulate = action === "simulate";
      const updated: Review = await request("requests/" + item.request_id + (simulate ? "/simulate" : "/decision"),
        simulate ? {version:item.version} : {version:item.version, action});
      select(updated.request_id);
      setQueue(rows => rows.map(r => r.request_id === updated.request_id ? updated : r));
    } catch (e) {
      await refresh();
      setError(e instanceof Error && e.message === "403" ? "An independent authorized reviewer must complete this action." : e instanceof Error && e.message === "409" ? "The request changed. Review the current evidence before deciding." :
        "Could not complete this action. Check your reviewer permissions and refresh.");
    } finally { setBusy(false); }
  }
  async function showTrace(id: string, cursor?: string) {
    setBusy(true);
    setError("");
    const end = cursor ? query.to_utc : Math.floor(Date.now()/1000)+1;
    try {
      const page = await request("trace", {from_utc:end-86400, to_utc:end, request_id:id || undefined, cursor});
      setQuery({request_id:id, to_utc:end});
      setTrace(page);
    } catch { setError("Trace unavailable. Refresh the search to try again."); }
    finally { setBusy(false); }
  }

  return <section className={styles.gate} aria-label="AgentGate">
    <header><div><span className={styles.kicker}><ShieldCheck size={16}/> AGENTGATE MCP</span>
      <h2>{trace ? "Request trace" : "Terraform simulations"}</h2></div>
      {token && <nav>
        <button disabled={busy} onClick={() => trace ? setTrace(null) : showTrace("")}>
          {trace ? <ArrowLeft size={16}/> : <History size={16}/>}{trace ? "Review queue" : "Audit explorer"}</button>
        <button disabled={busy} onClick={() => trace ? showTrace(query.request_id) : refresh()}><RefreshCw size={15}/> Refresh</button>
      </nav>}
    </header>
    {error && <p role="alert" className="incidentError">{error}</p>}
    {!token ? <div className={styles.login}><FileKey2 size={32}/><h3>Open the local review queue</h3>
      <p>Choose the reviewer.token file created by the demo launcher. Only this tab will hold your session.</p>
      <input aria-label="Reviewer credential" type="file" onChange={async e => {
        const file=e.target.files?.[0];
        e.target.value="";
        if (!file) return;
        try { if (file.size > 8192) throw new Error(); await onLogin((await file.text()).trim()); }
        catch { setError("Choose a valid, unexpired reviewer credential."); }
      }}/></div> : trace ? <>
      <Activity request={request}/>
      <form className={styles.search} onSubmit={e => {e.preventDefault(); void showTrace(String(new FormData(e.currentTarget).get("request_id")).trim());}}>
        <input key={query.request_id} aria-label="Request ID" name="request_id" defaultValue={query.request_id} placeholder="All request IDs"/>
        <button disabled={busy}>Search last 24 hours</button>
      </form>
      {trace.events.length===0 && <p>No matching events.</p>}
      {trace.events.map(event => <details key={event.id}><summary>
        <span>{event.outcome}</span> {event.tool} · {event.reason.replaceAll("_"," ")} <small>{date(event.at)} · {event.elapsed_ms} ms</small>
      </summary>
      <p>Request <code>{event.request_id}</code><br/>Trace <code>{event.trace_id}</code><br/>
        Subject {event.subject} · Client {event.client} · {event.environment ?? "No environment"}<br/>Policy {event.policy.slice(0,16)}</p></details>)}
      {trace.next_cursor && <button disabled={busy} onClick={()=>showTrace(query.request_id,trace.next_cursor!)}>Older events</button>}
    </> : !item ? <p role="status">{busy ? "Loading simulations…" : "No simulation requests for this team."}</p> :
      <div className={styles.split}>
        <aside><h3>Recent requests</h3>{queue.map(r => <button key={r.request_id} aria-pressed={r===item} onClick={()=>select(r.request_id)} disabled={busy}>
          <b>{r.review.review_id}</b><small>{r.team} / {r.review.environment} · Revision {r.review.revision}</small>
          <span>{r.status}</span><small>{r.request_id.slice(0,10)}</small></button>)}
          {cursor && <button disabled={busy} onClick={more}>Load more requests</button>}</aside>
        <article>
          <header><h3>{item.review.review_id}</h3><span className={"incidentBadge severity-"+item.review.risk}>{item.review.risk} risk</span></header>
          <p>Simulation only. Approval permits one report. No infrastructure will change.</p>
          <dl className={styles.counts}>{Object.entries(item.review.counts).map(([label,n])=><div key={label}><dt>{label}</dt><dd>{n}</dd></div>)}</dl>
          <p className={styles.meta}>Requested by {item.requester_label ?? item.requester} · {item.team} / {item.review.environment}<br/>
            Evidence captured {date(item.review.completed_at)} · Revision {item.review.revision}<br/>
            Binding <code>{item.binding}</code> · Expires {date(item.expires)}</p>
          <div role="status" className={styles.state}><b>{item.status}</b> · Terraform policy {item.review.decision.replaceAll("_"," ")}
            {item.report && <p>Simulated change report · {item.report.resources_destroyed} destroyed including replacements · Net change {item.report.net_resources}. No changes applied.</p>}
          </div>
          <nav>
            {item.status==="pending" && <>
              <button className={styles.primary} disabled={busy} onClick={()=>decide("approve")}><Check size={16}/> Approve simulation</button>
              <button disabled={busy} onClick={()=>decide("reject")}><X size={16}/> Reject</button>
            </>}
            {item.status==="approved" && <button className={styles.primary} disabled={busy} onClick={()=>decide("simulate")}>Generate report</button>}
            {item.status==="approved" && <button disabled={busy} onClick={()=>decide("withdraw")}>Withdraw approval</button>}
            <button disabled={busy} onClick={()=>showTrace(item.request_id)}>View request trace</button>
          </nav>
          <h3>Policy evidence · {item.review.findings.length}</h3>
          {[...item.review.findings].sort((a,b) => severityOrder.indexOf(a.severity)-severityOrder.indexOf(b.severity)).map((f,i)=><div className={styles.rule} key={i}>
            <span className={"incidentBadge severity-"+f.severity}>{f.severity}</span>
            <span>{labels[f.rule] ?? f.rule}</span><code>{f.rule} / {f.resource}</code>
          </div>)}
        </article>
      </div>}
  </section>;
}
