import React, { useEffect, useRef, useState } from "react";
import { LoaderCircle, ShieldCheck, X } from "lucide-react";
import agreement from "./agreement.json";
import "./agreement.css";

export function AgreementDocument() {
  return (
    <article className="agreement-document" aria-labelledby="agreement-title">
      <div className="agreement-heading">
        <ShieldCheck size={24} aria-hidden="true" />
        <div><h2 id="agreement-title">{agreement.title}</h2><p>协议版本 {agreement.version}</p></div>
      </div>
      <p className="agreement-intro">{agreement.intro}</p>
      {agreement.sections.map((section) => (
        <section key={section.title}>
          <h3>{section.title}</h3>
          <p>{section.text}</p>
        </section>
      ))}
    </article>
  );
}

export default function AgreementGate({ call, children }) {
  const [state, setState] = useState("checking");
  const [checked, setChecked] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const heading = useRef(null);

  async function check() {
    setState("checking");
    setError("");
    try {
      const accepted = await call("agreement_status");
      if (typeof accepted !== "boolean") throw new Error("invalid agreement status");
      setState(accepted ? "accepted" : "required");
    } catch {
      setState("failed");
      setError("无法读取协议确认状态。请重试，或退出后重新启动。");
    }
  }

  useEffect(() => { check(); }, []);
  useEffect(() => {
    if (state === "required") heading.current?.focus();
  }, [state]);

  async function accept() {
    if (!checked || busy) return;
    setBusy(true);
    setError("");
    try {
      if (await call("agreement_accept", { version: agreement.version }) !== true)
        throw new Error("agreement not accepted");
      setState("accepted");
    } catch {
      setError("未能保存协议确认，请重试。确认成功后才能进入软件。");
    } finally { setBusy(false); }
  }

  async function decline() {
    if (busy) return;
    setBusy(true);
    setError("");
    try {
      await call("agreement_decline");
      setState("declined");
    } catch {
      setError("退出未完成，请重试或关闭窗口。");
      setBusy(false);
    }
  }

  if (state === "accepted") return children;
  return (
    <div className="agreement-gate v-shell">
      <header className="titlebar" onMouseDown={(event) => {
        if (event.button === 0 && !event.target.closest("button"))
          call("win_drag").catch(() => {});
      }}>
        <div className="brand-inline"><div className="brand-mark" aria-hidden="true">X</div><strong>XMU FIT</strong><span className="brand-sep" aria-hidden="true">/</span><h1>使用前请阅读</h1></div>
        <button type="button" className="agreement-close" aria-label="退出软件" disabled={busy} onClick={decline}><X size={17} /></button>
      </header>
      {state === "required" ? (
        <main className="agreement-card v-glass" aria-labelledby="agreement-welcome">
          <div className="agreement-welcome"><h1 ref={heading} tabIndex={-1} id="agreement-welcome">欢迎使用 XMU FIT</h1><p>请阅读以下协议，并确认是否同意。确认前不会启动预约服务。</p></div>
          <div className="agreement-scroll" tabIndex={0} role="region" aria-label="软件使用协议全文"><AgreementDocument /></div>
          <div className="agreement-actions">
            <label className="agreement-consent"><input type="checkbox" checked={checked} disabled={busy} onChange={(event) => setChecked(event.target.checked)} /><span>我已阅读并同意《{agreement.title}》，了解预约、违约及账号使用风险。</span></label>
            {error && <p className="agreement-error" role="alert">{error}</p>}
            <div className="agreement-buttons"><button type="button" className="btn-ghost" disabled={busy} onClick={decline}>不同意并退出</button><button type="button" className="btn-primary" disabled={!checked || busy} onClick={accept}>{busy ? "正在处理…" : "同意并继续"}</button></div>
          </div>
        </main>
      ) : (
        <main className="agreement-loading" aria-live="polite">
          {state === "checking" && <><LoaderCircle className="spin" aria-hidden="true" /><p>正在读取协议确认状态…</p></>}
          {state === "declined" && <p>已拒绝协议，正在退出软件…</p>}
          {state === "failed" && <><p className="agreement-error" role="alert">{error}</p><button type="button" className="btn-primary" onClick={check}>重试</button></>}
          {state !== "declined" && <button type="button" className="btn-ghost" disabled={busy} onClick={decline}>退出软件</button>}
        </main>
      )}
    </div>
  );
}
