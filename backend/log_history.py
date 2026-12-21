"""On-demand, redacted pages from the application's retained log files."""
from datetime import date, time
from concurrent.futures import ThreadPoolExecutor

import diagnostics
from log_rows import parse_logs


class HistoryReader:
    """Keep file parsing off the controller's scheduling thread."""
    def __init__(self):
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix='Fitness-log-history')
        self.future = None
        self.generation = 0

    def start(self, request):
        if self.future is not None:
            self.future.cancel()
        self.generation += 1
        self.future = self.pool.submit(read_history, dict(request))
        return dict(history_job=self.generation)

    def poll(self, request):
        if request.get('job') != self.generation or self.future is None:
            return dict(error='历史查询已被更新，请重新查询')
        if not self.future.done():
            return dict(history_pending=True)
        return self.future.result()


def read_history(request):
    day = request.get('day', '')
    start, end = request.get('start', ''), request.get('end', '')
    query, module = request.get('query', ''), request.get('module', '')
    kind = request.get('kind', 'all')
    page = request.get('page', 0)
    if (not all(isinstance(v, str) for v in (day, start, end, query, module))
            or len(query) > 200 or len(module) > 30 or kind not in ('all', 'success', 'error')
            or type(page) is not int or not 0 <= page <= 100000):
        raise ValueError('历史日志筛选格式错误')
    if day:
        date.fromisoformat(day)
    if start:
        start = time.fromisoformat(start).strftime('%H:%M:%S')
    if end:
        end = time.fromisoformat(end).strftime('%H:%M:%S')
    if start and end and start > end:
        raise ValueError('结束时间必须晚于开始时间')
    path, error = diagnostics.log_status()
    if path is None:
        return dict(history=dict(rows=[], total=0, page=0, pages=0, modules=[], note=error or '日志尚未初始化'))
    rows = []
    files = 0
    for source in [path.with_name(path.name + f'.{i}') for i in range(diagnostics._backups, 0, -1)] + [path]:
        try:
            text = source.read_text(encoding='utf-8', errors='replace')
        except FileNotFoundError:
            continue
        except OSError:
            raise ValueError('历史日志文件暂时不可读') from None
        files += 1
        rows.extend(parse_logs(text))
    # Rotation is chronological. Date is retained in raw while the compact table shows time.
    rows = [r for r in rows if (not day or r['raw'].startswith(day))
            and (not start or r['time'][:8] >= start)
            and (not end or r['time'][:8] <= end)
            and (kind != 'success' or r['status'] == '预约成功')
            and (kind != 'error' or r['status'] in ('失败', '警告', '限流'))]
    modules = sorted({r['module'] for r in rows})
    rows = [r for r in rows if (not module or r['module'] == module)
            and query.strip().lower() in ' '.join(str(v) for v in r.values()).lower()]
    total = len(rows)
    pages = (total + 99) // 100
    page = min(page, max(0, pages - 1))
    return dict(history=dict(rows=rows[page * 100:(page + 1) * 100], total=total,
                             page=page, pages=pages, modules=modules,
                             note=f'保留的 {files} 个日志文件 · 历史快照，点击查询刷新'))
