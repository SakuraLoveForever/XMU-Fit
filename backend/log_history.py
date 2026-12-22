"""On-demand, redacted pages from the application's retained log files."""
from datetime import date, time
from concurrent.futures import ThreadPoolExecutor
import re

import diagnostics
from log_rows import parse_logs


def _booking_event(row):
    """Select execution evidence from old and current logs, before pagination."""
    raw = row['raw'].split('\n', 1)[0]
    if any(marker in raw for marker in (
            '队列任务场次筛选', '队列任务等待重试', '队列任务完成', '队列任务结束',
            '提交预约 date=', '预约提交业务结果', '预约成功', 'BOOKED',
            '停止自动预约', '开始自动预约', '已选场次会话准备优先重试',
            '场馆详情读取超时', '自动激活场馆上下文暂未完成',
            'getInterval 提示')):
        return True
    if '预约阶段耗时' in raw and ('phase=query_first ' in raw or
            ('phase=total ' in raw and re.search(r'outcome=(?:success|failed|unknown|cancelled)\b', raw))):
        return True
    # Successful transport calls are noisy. Keep failed preparation/submission
    # calls, including older entries whose error type lives in a traceback.
    return ('HTTP请求失败' in raw and bool(re.search(
        r'path=\S*/(?:getInterval|getStadiumDetails|chooseVerify|captcha|addOrder)(?:\s|$)', raw, re.I)))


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
    timeline = request.get('timeline', False)
    if (not all(isinstance(v, str) for v in (day, start, end, query, module))
            or len(query) > 200 or len(module) > 30 or kind not in ('all', 'success', 'error')
            or type(page) is not int or not 0 <= page <= 100000 or type(timeline) is not bool):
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
            and (not timeline or _booking_event(r))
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
                             note=f'保留的 {files} 个日志文件 · ' +
                             ('预约执行事件按记录顺序显示，每页 100 条 · ' if timeline else '') +
                             '历史快照，点击查询刷新'))
