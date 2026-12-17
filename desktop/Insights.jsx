// The controller already builds the account-scoped report on its reader lane.
// Keep the complete source report available if its wording changes.
export default function Insights({ text }) {
  const result =
    /任务成功率 (\S+?)，确认 (\d+) \/ 已授权目标日 (\d+).*?；未知 (\d+)/.exec(
      text,
    );
  const observations = [...text.matchAll(/^星期(\S+) (\d{2}:00)：(\d+)$/gm)]
    .map(([, day, hour, count]) => ({
      label: "周" + (" 一二三四五六日"[Number(day)] || day) + " · " + hour,
      count: Number(count),
    }))
    .sort((a, b) => b.count - a.count)
    .slice(0, 5);
  if (!result) return <pre className="p-report">{text}</pre>;
  return (
    <>
      <div className="metrics">
        <div>
          任务成功率<strong>{result[1]}</strong>
        </div>
        <div>
          确认 / 授权目标日
          <strong>
            {result[2]} / {result[3]}
          </strong>
        </div>
        <div>
          结果未知<strong>{result[4]}</strong>
        </div>
      </div>
      {!!observations.length && (
        <div className="bars">
          <h3>观察到空位的时段</h3>
          <p>按观察段数展示前五项，包含首次观察和采样中断后的再次观察。</p>
          {observations.map(({ label, count }) => (
            <div key={label}>
              <span>{label}</span>
              <meter
                aria-label={label}
                value={count}
                min={0}
                max={observations[0].count}
              />
              <b>{count} 段</b>
            </div>
          ))}
        </div>
      )}
      <details>
        <summary>完整统计和余量变化</summary>
        <pre className="p-report">{text}</pre>
      </details>
    </>
  );
}
