import { invoke } from "@tauri-apps/api/core";
import "./splash.css";

const params = new URLSearchParams(window.location.search);
const mode = params.get("mode") || "boot";
const version = params.get("ver") || "v1.1.4";
const pageName = params.get("page") || "预约大厅";
const statusTag = params.get("status") || "STANDBY READY";
const isLive = params.get("live") === "1";
const needsAgreement = params.get("agreement") === "required";

const stage = document.getElementById("stage");
const dotsHtml = '<span class="live-dots" aria-hidden="true"><i>.</i><i>.</i><i>.</i></span>';

function escapeHtml(s) {
  return String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}

function sendSkip() {
  invoke("request", { payload: { action: "splash_skip" } }).catch(() => {});
}

window.addEventListener("keydown", (e) => {
  if (e.key === "Escape" || e.key === " " || e.key === "Enter") sendSkip();
});

if (mode === "tray") {
  stage.innerHTML = `
    <div class="tray-float${isLive ? " is-live" : ""}" id="trayRoot">
      <div class="tf-blade"></div>
      <div class="tf-iris tf-iris-a"></div>
      <div class="tf-iris tf-iris-b"></div>
      <div class="tf-diamond">
        <svg viewBox="0 0 36 36">
          <path d="M10 10 L26 26" stroke="#ffffff" stroke-width="3.2" stroke-linecap="round"/>
          <path d="M26 10 L10 26" stroke="${isLive ? "#5df2b8" : "#c4b5fd"}" stroke-width="3.2" stroke-linecap="round"/>
        </svg>
      </div>
      <div class="tf-pill">
        <i class="tf-dot"></i>
        <div class="tf-text">
          <span class="tf-kicker">${escapeHtml(statusTag)}</span>
          <span class="tf-sep">·</span>
          <span class="tf-page">正在展开 ${escapeHtml(pageName)}${dotsHtml}</span>
        </div>
      </div>
    </div>
  `;

  const root = document.getElementById("trayRoot");
  root.addEventListener("click", sendSkip);

  window.__trayBurst = () => {
    root.classList.add("is-burst");
  };
  setTimeout(() => root.classList.add("is-burst"), 470);
} else {
  stage.innerHTML = `
    <div class="boot-float" id="bootRoot">
      <div class="bf-emblem">
        <div class="bf-halo"></div>
        <svg class="bf-svg" viewBox="0 0 176 176">
          <defs>
            <linearGradient id="gA" x1="0%" y1="0%" x2="100%" y2="100%">
              <stop offset="0%" stop-color="#c084fc" stop-opacity="0.98"/>
              <stop offset="52%" stop-color="#6c4ef2" stop-opacity="0.22"/>
              <stop offset="100%" stop-color="#5df2b8" stop-opacity="0.95"/>
            </linearGradient>
            <linearGradient id="gB" x1="100%" y1="0%" x2="0%" y2="100%">
              <stop offset="0%" stop-color="#5df2b8" stop-opacity="0.9"/>
              <stop offset="58%" stop-color="#a980ff" stop-opacity="0.16"/>
              <stop offset="100%" stop-color="#e5dcff" stop-opacity="0.78"/>
            </linearGradient>
          </defs>
          <circle cx="88" cy="88" r="78" fill="none" stroke="rgba(188,166,255,0.22)" stroke-width="1" stroke-dasharray="2 7"/>
          <g class="bf-ring-cw">
            <circle cx="88" cy="88" r="71" fill="none" stroke="url(#gA)" stroke-width="1.8" stroke-linecap="round" stroke-dasharray="128 320"/>
            <circle cx="159" cy="88" r="3" fill="#5df2b8"/>
          </g>
          <g class="bf-ring-ccw">
            <circle cx="88" cy="88" r="58" fill="none" stroke="url(#gB)" stroke-width="1.35" stroke-linecap="round" stroke-dasharray="84 282"/>
            <circle cx="30" cy="88" r="2.4" fill="#d6c8ff"/>
          </g>
        </svg>
        <div class="bf-core" id="bfCore">
          <i class="bf-sheen"></i>
          <svg class="bf-x" viewBox="0 0 40 40">
            <defs>
              <linearGradient id="xG1" x1="0%" y1="0%" x2="100%" y2="100%">
                <stop offset="0%" stop-color="#ffffff"/>
                <stop offset="100%" stop-color="#c4b5fd"/>
              </linearGradient>
              <linearGradient id="xG2" x1="100%" y1="0%" x2="0%" y2="100%">
                <stop offset="0%" stop-color="#5df2b8"/>
                <stop offset="52%" stop-color="#ffffff"/>
                <stop offset="100%" stop-color="#a980ff"/>
              </linearGradient>
            </defs>
            <path class="bf-x-s1" d="M11 10.5 L29 29.5" stroke="url(#xG1)" stroke-width="3.7" stroke-linecap="round" fill="none"/>
            <path class="bf-x-s2" d="M29 10.5 L11 29.5" stroke="url(#xG2)" stroke-width="3.7" stroke-linecap="round" fill="none"/>
          </svg>
        </div>
      </div>

      <div class="bf-pod" id="bfPod">
        <div class="bf-head">
          <span class="bf-title">XMU FIT</span>
          <span class="bf-ver">${escapeHtml(version)}</span>
        </div>
        <div class="bf-track"><div class="bf-beam" id="bfBeam"></div></div>
        <div class="bf-status" id="bfStatus">
          <i class="bf-led"></i>
          <span id="bfStatusText">${needsAgreement ? "正在准备使用协议" : "正在启动预约引擎"}${dotsHtml}</span>
        </div>
      </div>
    </div>
  `;

  const root = document.getElementById("bootRoot");
  const core = document.getElementById("bfCore");
  const pod = document.getElementById("bfPod");
  const beam = document.getElementById("bfBeam");
  const statusText = document.getElementById("bfStatusText");

  root.addEventListener("click", sendSkip);

  setTimeout(() => {
    if (!pod.classList.contains("is-ready")) {
      beam.style.width = "64%";
      statusText.innerHTML = `${needsAgreement ? "正在加载使用说明" : "正在初始化场馆与防重模块"}${dotsHtml}`;
    }
  }, 360);

  setTimeout(() => {
    if (!pod.classList.contains("is-ready")) {
      beam.style.width = "88%";
      statusText.innerHTML = `${needsAgreement ? "即将显示使用协议" : "正在同步会话凭证与场次余量"}${dotsHtml}`;
    }
  }, 820);

  window.__splashReady = () => {
    core.classList.add("is-ready");
    pod.classList.add("is-ready");
    beam.style.width = "100%";
    statusText.textContent = needsAgreement ? "请阅读并确认使用协议" : "预约驾驶舱已就绪";
    setTimeout(() => root.classList.add("is-exit"), 150);
  };
}
