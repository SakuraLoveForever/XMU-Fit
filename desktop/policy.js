export const pad = n => String(n).padStart(2, "0");
export function beijingMinute(value) {
  if (value && !/(Z|[+-]\d\d:?\d\d)$/i.test(value))
    return (value.length === 10 ? value+"T00:00" : value.replace(" ", "T")).slice(0,16);
  const ms = value ? Date.parse(value) : Date.now();
  return new Date(ms + 8 * 3600000).toISOString().slice(0,16);
}
export function rowsOf(text) {
  return [...new Set(String(text || "").split(",").map(s => s.trim()).filter(Boolean))];
}
export function toggleTime(rows, time) {
  return rows.includes(time) ? rows.filter(t => t !== time) : [...rows,time];
}
export function shifted(rows, index, step) {
  const result = rows.slice(), target = index+step;
  if (target >= 0 && target < rows.length && index >= 0 && index < rows.length)
    [result[index], result[target]] = [result[target], result[index]];
  return result;
}
export function rulesOf(text) {
  return Object.fromEntries(rowsOf(text).map(row => row.split("=")));
}
export function updateRule(rules, slot, value) {
  const copy = {...rules};
  if (value) copy[slot] = value;
  else delete copy[slot];
  return Object.entries(copy).map(([time, stamp]) => time+"="+stamp).join(",");
}
