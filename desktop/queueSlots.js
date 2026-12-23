// Timetable options are scoped to the task's sport, venue and booking mode.
export function taskScope(task) {
  return task?.slot_scope || task?.court || {};
}

export function sameSlotScope(left, right) {
  if (!["category_id", "stadium_id", "venue_id"].every((key) =>
    left?.[key] != null && String(left[key]) !== "" && String(left[key]) === String(right?.[key]))) return false;
  const mode = (scope) => String(scope.category_id) === "3" ? scope.badminton_mode || "time" : "";
  if (mode(left) !== mode(right)) return false;
  if (mode(left) === "time") return true;
  return left.area_id != null && String(left.area_id) !== "" && String(left.area_id) === String(right?.area_id);
}

function rangeCovered(range, times) {
  const minute = (clock) => Number(clock.slice(0, 2)) * 60 + Number(clock.slice(3, 5));
  let cursor = minute(range.slice(0, 5));
  const end = minute(range.slice(6));
  for (const time of [...times].sort()) {
    const start = minute(time.slice(0, 5));
    const stop = minute(time.slice(6));
    if (start > cursor) break;
    if (stop > cursor) cursor = stop;
    if (cursor >= end) return true;
  }
  return false;
}

export function queueSlotState(task, state) {
  const scope = taskScope(task);
  const day = task.mode === "once" ? task.date : task.display_date;
  const table = (state.queue?.slot_tables || []).find((row) => sameSlotScope(scope, row.scope));
  const live = sameSlotScope(scope, state.court) ? (state.slots || []).filter((row) => !row.paid) : [];
  const matchingPresets = (state.presets || []).filter((row) => sameSlotScope(scope, taskScope(row)));
  const hasTargetTable = !!(day && table?.days?.[day]);
  const tableTimes = table ? Object.entries(table.days).filter(([date]) => !hasTargetTable || date === day).flatMap(([, times]) => times) : [];
  const hasTargetLive = !!(day && live.some((row) => row.date === day));
  const liveTimes = live.filter((row) => !hasTargetLive || row.date === day).map((row) => row.time);
  const options = [...new Set([...tableTimes, ...liveTimes, ...matchingPresets.flatMap((row) => row.times || []), ...(task.times || [])])].sort();
  // Preset choices are preferences. Only a fetched table for the target day can verify a choice.
  const coverage = table?.coverage?.[day];
  const known = day && coverage?.complete && coverage?.opened && table?.days?.[day] ? table.days[day] : null;
  const absent = known ? (task.times || []).filter((time) => !known.includes(time)) : [];
  const missing = absent.filter((time) => rangeCovered(time, known));
  const pending = absent.filter((time) => !missing.includes(time));
  const preview = state.queue?.slot_preview;
  const ownPreview = preview && sameSlotScope(scope, preview.scope) ? preview : {};
  let note = "";
  if (!task.any_time) {
    if (ownPreview.loading) note = "正在读取该项目、场馆的官方时段表…";
    else if (ownPreview.error) note = ownPreview.error;
    else if (missing.length) note = `已选时段 ${missing.join("、")} 未出现在 ${day} 的该馆免费时段表中，请核对并编辑。原选择已保留，自定义时段仍可保存，执行前会再次核验。`;
    else if (!known || pending.length) note = "当前入场日的官方时段表尚未完整覆盖所选时间，已有选择和自定义时段待核验。其他日期的同馆时段仅供参考，预约前仍会再次查询。";
    else note = `已按 ${day} 的该项目、场馆免费时段表核对，名额以实际执行时为准。`;
  }
  return { options, missing, note, loading: !!ownPreview.loading, verified: !!known && !pending.length };
}
