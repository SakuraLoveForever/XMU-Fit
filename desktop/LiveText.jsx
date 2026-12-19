import React from "react";

const ELLIPSIS_RE = /(?:…|\.{3,})\s*$/;

export function LiveDots() {
  return (
    <span className="live-dots" aria-hidden="true">
      <i>.</i>
      <i>.</i>
      <i>.</i>
    </span>
  );
}

export default function LiveText({ text, active = true }) {
  const str = String(text ?? "");
  if (!str) return null;
  if (active && ELLIPSIS_RE.test(str)) {
    return (
      <>
        {str.replace(ELLIPSIS_RE, "")}
        <LiveDots />
      </>
    );
  }
  return str;
}
