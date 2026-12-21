// Keep a receipt tied to its session while list snapshots are being completed.
export function receiptKey(row) {
  return row.display_key || row.cancel_key ||
    JSON.stringify([row.date, row.time, row.venue, row.campus]);
}

export function resolveReceipt(anchor, records, loading) {
  if (!anchor) return null;
  const matches = records.filter((row) => receiptKey(row) === receiptKey(anchor));
  if (matches.length === 1) return matches[0];
  // A list placeholder has no session yet. Wait for the complete order before
  // adopting its only session, so partial responses cannot pick a sibling.
  if (!loading && !anchor.date && !anchor.time && anchor.order_key) {
    const sessions = records.filter((row) => row.order_key === anchor.order_key);
    if (sessions.length === 1) return sessions[0];
  }
  return loading ? { ...anchor, qr_payload: "" } : null;
}
