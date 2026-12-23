"""Display-only, redacted rows shared by every log viewer."""
from functools import lru_cache
import re

from diagnostics import LOG_START, redact

_NUMBER = r'\d+(?:\.\d+)?'


def _metric(message, field, chinese=''):
    match = re.search(r'\b' + field + r'=(' + _NUMBER + r')\b', message)
    if match:
        number = float(match[1])
        return (f'{number / 1000:.3f}'.rstrip('0').rstrip('.') + ' s') if number >= 1000 else match[1] + ' ms'
    return (re.search(chinese, message)[1] if chinese and re.search(chinese, message) else '')


def _summary(message, module):
    if module == '耗时':
        phase = re.search(r'\bphase=([a-z_]+)\b', message)
        labels = dict(query_start='本轮查询距计划时间（含重试）', query_first='首次查询相对计划时间的偏差',
                      query_retry='重试前准备耗时', query='查询完成时本轮累计耗时', prepare='校方预校验与获取验证码执行耗时',
                      ocr='本地识别验证码执行耗时', solve='本地识别验证码执行耗时', total='本轮总耗时', round='本轮总耗时',
                      candidate='选定场次时本轮累计耗时', submit='提交预约执行耗时', login='登录检查执行耗时',
                      reconcile='核对预约记录', warm='准备场馆', captcha_fetch='获取验证码')
        sport = re.search(r'\bsport=(羽毛球|乒乓球|健身房|网球)(?=\s|$)', message)
        label = labels.get(phase[1] if phase else '', '预约阶段计时')
        if phase and phase[1] == 'query_retry':
            first = re.search(r'\bfirst=(\d{2}:\d{2}:\d{2}\.\d{3})(?=\s|$)', message)
            if first:
                label = f'重试（首查 {first[1]}）· 本轮准备耗时'
        return (sport[1] + ' · ' if sport else '') + label
    if module == '网络':
        path = re.search(r'\bpath=([^\s?]+)', message)
        if path:
            endpoint = path[1].rsplit('/', 1)[-1]
            labels = dict(orderDetails='查询订单详情', mySubscribe='预约列表', getInterval='查询场次',
                          chooseVerify='预约预校验', captcha='获取验证码', addOrder='提交预约',
                          cancelOrder='取消预约', checkLogin='验证登录', getStadiumDetails='场馆详情',
                          getVenueConfig='场馆预约配置', getStadiumList='场馆列表', getCategoryStadium='运动分类场馆')
            label = next((v for k, v in labels.items() if k.lower() == endpoint.lower()), '网络请求')
            suffix = ' · 请求失败' if '请求失败' in message else ' · 服务端要求退避' if '退避信号' in message else ''
            kind = re.search(r'\berror_kind=(\w+)\b', message)
            if kind:
                suffix = ' · ' + dict(connect_timeout='连接超时', read_timeout='读取响应超时', timeout='请求超时',
                                      connection_error='连接失败', request_error='请求失败').get(kind[1], '请求失败')
            return label + suffix
    if '场次查询成功' in message:
        count = re.search(r'\bcount=(\d+)', message)
        available = re.search(r'\bavailable=(\d+)', message)
        sport = re.search(r'\bsport=(\S+)', message)
        campus = re.search(r'\bcampus=(\S+)', message)
        prefix = ' · '.join(m[1] for m in (sport, campus) if m)
        return (prefix + ' · ' if prefix else '') + (f'{count[1]} 个时段' if count else '场次查询完成') + (f'，{available[1]} 个有余量' if available else '')
    if message.startswith(('订单同步完成', '订单同步未完成')):
        fields = {key: re.search(r'\b' + key + r'=(\d+)\b', message)
                  for key in ('count', 'cache_hits', 'detail_requests', 'list_requests')}
        labels = ('共 {} 条', '缓存命中 {} 条', '实际查询 {} 条详情', '{} 次列表请求')
        parts = [message.split(' ', 1)[0]]
        parts.extend(label.format(match[1]) for label, match in zip(labels, fields.values()) if match)
        return ' · '.join(parts)
    if '监控订单核对完成' in message:
        pages = re.search(r'\bpages=(\d+)', message)
        details = re.search(r'\bdetails=(\d+)', message)
        parts = [f'核对 {pages[1]} 页' if pages else '订单核对完成']
        if details:
            parts.append(f'{details[1]} 条详情')
        parts.append('已跳过无关历史' if 'history_omitted=True' in message else '已核对完整历史')
        return ' · '.join(parts)
    if re.match(r'poll \d+', message):
        number = re.match(r'poll (\d+)', message)[1]
        campus = re.search(r'poll \d+ (翔安|思明)', message)
        result = '暂无符合条件的场次' if 'available False' in message or '无符合场次' in message else '查询完成'
        return f'{campus[1] + " · " if campus else ""}第 {number} 轮 · {result}'
    clean = re.sub(r'\s+(?:elapsed_ms|headers_ms|after_headers_ms|interval_ms)=[^\s]+', '', message)
    clean = re.sub(r'\bdate=(\d{4}-\d{2}-\d{2})', r'日期 \1', clean)
    clean = re.sub(r'\btime=(\d{2}:\d{2}-\d{2}:\d{2})', r'时段 \1', clean)
    clean = re.sub(r'\bdelay_minutes=(\d+)', r'\1 分钟后取消', clean)
    clean = re.sub(r'\bsport=(\S+)', r'运动 \1', clean)
    clean = re.sub(r'\bcampus=(\S+)', r'校区 \1', clean)
    clean = re.sub(r'\bstatus=(-?\d+)\s*', '', clean)
    clean = re.sub(r'\binfo=', '', clean)
    clean = re.sub(r"\b(?:dates|times)=\[([\d:, '\-]*)\]", lambda m: m[1].replace("'", ""), clean)
    clean = re.sub(r'\binterval_seconds=([\d.]+)', r'每 \1 秒查询', clean)
    clean = re.sub(r'\battempt=(\d+)', r'第 \1 次', clean)
    clean = re.sub(r'\b(?:type=\w+|in_flight=False|reason=)', '', clean)
    clean = clean.replace('in_flight=True', '仍有请求正在提交')
    clean = clean.replace('priority=latest', '较晚优先').replace('priority=earliest', '较早优先')
    if message.startswith('队列预检'):
        clean = re.sub(r'\bstage=(login|orders|qualification)\b',
                       lambda m: dict(login='登录检查', orders='订单核对', qualification='场馆资格与会话准备')[m[1]], clean)
    if message.startswith('队列场次详情'):
        clean = clean.replace('kind=first', '首轮完整场次').replace('kind=changed', '场次变化')
        clean = re.sub(r'\bcourts=(\S+)', lambda m: '场地详情 ' + '，'.join(
            f'场地 {parts[0]} 余量 {parts[1]}（{parts[2]}）' if len(parts := item.split(':', 2)) == 3 else item
            for item in m[1].split(',')), clean)
    if message.startswith('队列时段校验'):
        clean = clean.replace('complete=True', '已确认时段表完整并开放').replace('complete=False', '尚未确认时段表完整开放')
    if message.startswith('队列失败汇总'):
        outcomes = re.search(r'\boutcomes=(\S+)', clean)
        labels = dict(missing='目标时段不存在', incomplete='时段表不完整', network='网络异常', unopened='尚未开放',
                      captcha='验证码异常', full='目标时段无余量', submit='提交失败', other='其他原因')
        if outcomes:
            counts = '，'.join(f'{labels.get(key, key)} {count} 次' for item in outcomes[1].split(',')
                              if len(pair := item.split(':', 1)) == 2 for key, count in [pair]) or outcomes[1]
            clean = clean[:outcomes.start()] + '分类统计 ' + counts + clean[outcomes.end():]
        for field, label in (('attempts', '执行轮次'), ('queries', '成功查询次数'), ('last', '最近原因')):
            clean = re.sub(r'\b' + field + '=', label + ' ', clean)
    for field, label in (('available_times', '当日有余量时段'), ('locked_times', '已锁定目标时段'),
                         ('targets', '目标时段'), ('selected', '选中时段'), ('error_type', '异常类型'), ('remaining', '余量'),
                         ('timetable', '校方时段'), ('missing', '本轮未返回的目标时段'), ('courts', '场地详情'), ('opening', '计划启动')):
        clean = re.sub(r'\b' + field + r'=', label + ' ', clean)
    return ' '.join(clean.split())


def _module(message):
    if message.startswith('预约阶段耗时 '):
        return '耗时'
    if message.startswith('HTTP') or 'HTTP请求' in message:
        return '网络'
    if '测试' in message or any(w in message for w in ('BOOKED', 'CANCELLED', 'cycles ', 'cancel check')):
        return '测试'
    if '取消' in message and '查询已取消' not in message:
        return '取消'
    if any(w in message for w in ('验证码', 'captcha', 'OCR')):
        return '验证码'
    if any(w in message for w in ('通知', '飞书', 'pushplus', '邮件')):
        return '通知'
    if any(w in message for w in ('登录', '认证', '会话', 'CAS', 'checkLogin', '二维码')):
        return '登录'
    if any(w in message for w in ('核对', '订单', '防重', '历史')):
        return '订单'
    if any(w in message for w in ('场次查询', '队列场次详情', '队列时段校验', '监控轮询', 'poll ', 'query retry')):
        return '场次'
    if any(w in message for w in ('自动预约', '监控日期', '任务', '停止蹲守', 'END ')):
        return '任务'
    if any(w in message for w in ('预约', '目标名额')):
        return '预约'
    return '系统'


def _status(message, level, module, http):
    if module == '耗时':
        outcome = re.search(r'\boutcome=([a-z_]+)\b', message)
        labels = dict(success='已完成', retry='等待中', failed='失败', unknown='警告',
                      cancelled='已停止', started='进行中')
        return labels.get(outcome[1] if outcome else '', '失败' if level in ('ERROR', 'CRITICAL') else '信息')
    if http == '429' or 'rate_limited=True' in message or any(w in message for w in ('请求频繁', '请求受限', '限流', 'BACKOFF')):
        return '限流'
    if module == '网络':
        if http.isdigit() and int(http) >= 400 or any(w in message for w in ('请求失败', '请求异常')):
            return '失败'
        if '退避信号' in message:
            return '警告'
        return '请求成功' if http.isdigit() else '信息'
    if any(w in message for w in ('结果未知', '待核对', '待核实', '取消待核对')):
        return '警告'
    if any(w in message for w in ('已确认取消', '已取消', 'CANCELLED')):
        return '已取消'
    if '停止' in message and not any(w in message for w in ('失败', '异常')) or message.startswith('END '):
        return '已停止'
    if any(w in message for w in ('未成功', '未通过', '未确认', '拒绝', '失败', '异常', 'HALT')) or level in ('ERROR', 'CRITICAL'):
        return '失败'
    code = re.search(r'\bstatus=(-?\d+)\b', message)
    if code and code[1] != '1' and ('业务结果' in message or '预约预校验完成' in message):
        return '失败'
    if re.match(r'预约成功(?:\s|$)', message) or '预约提交业务结果' in message and code and code[1] == '1' or message.startswith('BOOKED '):
        return '预约成功'
    if module == '场次' and ('available False' in message or re.search(r'\bavailable=0\b', message) or '无符合场次' in message):
        return '无余量'
    if '确认接收通知' in message:
        return '已接收'
    if module == '登录' and any(w in message for w in ('登录成功', '续登成功', '验证通过', '认证交接完成')):
        return '已登录'
    if any(w in message for w in ('核对完成', '同步完成', '已同步')):
        return '已同步'
    if any(w in message for w in ('测试预约已登记', '等待', '暂时失败', '重新检查')):
        return '等待中'
    if message.startswith('订单同步完成'):
        return '已同步'
    if message.startswith('订单同步未完成'):
        return '警告'
    if '软件启动' in message:
        return '已启动'
    if level == 'WARNING':
        return '警告'
    if any(w in message for w in ('查询成功', '业务结果 status=1', '预校验完成 status=1')):
        return '请求成功'
    if any(w in message for w in ('开始', '正在', '提交预约', '预约预校验', '自动验证码处理')):
        return '进行中'
    return '信息'


@lru_cache(maxsize=2048)
def _row(raw):
    # Only _parse's redacted records reach this cache. A rolling display window
    # reuses unchanged rows instead of reinterpreting all 500 for each append.
    first = raw.split('\n', 1)[0]
    match = LOG_START.match(first)
    message = match['message'] if match else first
    level = match['level'] or '' if match else ''
    # Do not interpret the visible prefix of a masked number as a measurement.
    if '[已隐藏]' in message:
        message = re.sub(r"\b(?:dates|times)=\[.*?\[已隐藏\].*?\](?=\s|$)", '', message)
        message = re.sub(r'\b(?:status|count|available|elapsed_ms|interval_ms|date|time|attempt|interval_seconds)='
                         r'\S*\[已隐藏\]\S*', '', message).strip()
    module = _module(message)
    if module == '网络' and '请求失败' in message and 'error_kind=' not in message:
        # Older releases stored transport types only in the attached traceback.
        historical = re.findall(r'^requests\.exceptions\.(ConnectTimeout|ReadTimeout|Timeout|ConnectionError):', raw, re.M)
        if historical:
            kind = dict(ConnectTimeout='connect_timeout', ReadTimeout='read_timeout', Timeout='timeout', ConnectionError='connection_error')[historical[-1]]
            message += ' error_kind=' + kind
    code = re.search(r'\bHTTP\s+(\d{3})\b', message)
    if not code and module == '网络':
        code = re.search(r'\bstatus=(\d{3})\b', message)
    http = code[1] if code else ''
    old_http = re.search(r'HTTP \{([^}]+)\}', message)
    if old_http:
        http = ', '.join(re.findall(r'\b(\d{3}):', old_http[1]))
    duration = _metric(message, 'elapsed_ms', r'查询 (' + _NUMBER + r'\s*ms)\b')
    interval = _metric(message, 'interval_ms', r'启动间隔 (' + _NUMBER + r'\s*s)\b')
    return (match['time'].replace(',', '.') if match and '[' not in match['time'] else '', module,
            _status(message, level, module, http), _summary(message, module), http, duration, interval, raw)


@lru_cache(maxsize=6)
def _parse(text):
    records = []
    for line in text.splitlines():
        if LOG_START.match(line) or not records:
            if line.strip():
                records.append(line)
        elif line.strip():
            records[-1] += '\n' + line
    return tuple(_row(record) for record in records)


def parse_logs(text):
    """Keep source ordering, group tracebacks, and copy cached rows for callers."""
    safe = redact(text) if isinstance(text, str) else ''
    keys = ('time', 'module', 'status', 'message', 'http', 'duration', 'interval', 'raw')
    return [dict(zip(keys, row)) for row in _parse(safe)]
