"use client";

import { useEffect, useState } from "react";
import { ArrowRight, ShieldCheck } from "lucide-react";
import { AgentGate } from "../agentgate";
import styles from "./page.module.css";

type Config = {acr?:string;issuer:string;client:string;organization:string;profile:string};
type Workspace = {team:string;environments:string[];database:string;retention_days:number;policy:string;
  sources:{name:string;kind:string;environment:string;configured:boolean}[]};

function encode(bytes:Uint8Array) {
  return btoa(String.fromCharCode(...bytes)).replaceAll("+","-").replaceAll("/","_").replace(/=+$/,"");
}
const random = () => encode(crypto.getRandomValues(new Uint8Array(32)));
const redirect = () => location.origin+"/gateway";

async function signIn(config:Config) {
  const state=random(), verifier=random();
  const challenge=await crypto.subtle.digest("SHA-256",new TextEncoder().encode(verifier));
  sessionStorage.setItem("login",JSON.stringify({state,verifier}));
  const params=new URLSearchParams({response_type:"code",client_id:config.client,scope:"openid",
    redirect_uri:redirect(),state,code_challenge:encode(new Uint8Array(challenge)),code_challenge_method:"S256"});
  if(config.acr)params.set("acr_values",config.acr);
  location.assign(config.issuer+"/protocol/openid-connect/auth?"+params);
}

export default function Console() {
  const [config,setConfig]=useState<Config>();
  const [session,setSession]=useState<{token:string;workspace:Workspace}>();
  const [error,setError]=useState("");
  const [waiting,setWaiting]=useState(true);
  useEffect(()=>{
    let active=true;
    let timer:ReturnType<typeof setTimeout>;
    async function start(){
      const cfg:Config=await (await fetch("/auth/config")).json();
      if(!active)return;
      setConfig(cfg);
      const query=new URLSearchParams(location.search);
      if(!query.size)return;
      history.replaceState(null,"","/gateway");
      const login=JSON.parse(sessionStorage.getItem("login")??"null");
      sessionStorage.removeItem("login");
      const code=query.get("code");
      if(!code || !login || login.state!==query.get("state") || (query.has("iss") && query.get("iss")!==cfg.issuer))throw Error();
      const response=await fetch(cfg.issuer+"/protocol/openid-connect/token",{method:"POST",
        body:new URLSearchParams({client_id:cfg.client,grant_type:"authorization_code",code,
          redirect_uri:redirect(),code_verifier:login.verifier})});
      if(!response.ok)throw Error();
      const {access_token:token,expires_in}=await response.json();
      const workspace=await fetch("/agentgate/workspace",{headers:{Authorization:"Bearer "+token}});
      if(!workspace.ok)throw Error();
      if(active){
        setSession({token,workspace:await workspace.json()});
        timer=setTimeout(()=>{setSession(undefined);setError("Session expired. Sign in to continue.");},expires_in*1000);
      }
    }
    start().catch(()=>{if(active)setError("Could not open the workspace. Verify your reviewer access and try again.");})
      .finally(()=>{if(active)setWaiting(false);});
    return ()=>{active=false;clearTimeout(timer);};
  },[]);
  const w=session?.workspace;
  return <div className={styles.shell}>
    <div className={styles.bar}><strong><ShieldCheck size={22}/> AgentGate</strong>
      <span>{config?.organization} · {config?.profile}</span>
      {session && <button onClick={()=>location.replace("/gateway")}>Close session</button>}</div>
    <div className={styles.content}>
    {w && session ? <>
      <details className={styles.info}><summary>{w.team} / {w.environments.join(", ")} · Workspace settings</summary>
        <p>{w.database} · {w.retention_days} days of audit retention · Policy {w.policy}</p>
        <p>Agent endpoint <code>{location.origin}/mcp</code></p>
        {w.sources.map(s=><p key={s.name}>{s.name} · {s.kind} / {s.environment} · {s.configured?"Configured":"Missing credential"}</p>)}
      </details>
      <AgentGate api="" token={session.token} onLogin={async()=>{}}/>
    </> : <div className={styles.login}>
      <ShieldCheck size={38}/><h1>Review a change</h1>
      <p>Inspect Terraform evidence and authorize a single simulated report. Infrastructure stays unchanged.</p>
      {error && <p role="alert">{error}</p>}
      {config && <button disabled={waiting} onClick={()=>signIn(config).catch(()=>setError("Use HTTPS or loopback to sign in."))}>
        {waiting?"Connecting…":"Sign in as reviewer"} <ArrowRight size={16}/></button>}
      {!config && !waiting && <button onClick={()=>location.reload()}>Retry</button>}
    </div>}
    </div>
  </div>;
}
