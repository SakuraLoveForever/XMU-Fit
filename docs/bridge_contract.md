# 本机桥接协议

Python 子进程 stdin/stdout 为 UTF-8 JSONL。每行请求 `{ "action": "snapshot" }`，除单字段查看外，每行响应为完整状态。除请求响应外 stdout 不输出其他内容。轮询 snapshot 即取得异步结果。错误以顶层 `error` 中文文本返回。

顶层字段 `closed,offline,status,account,has_session,login_pending,busy,draining,queued_action,monitoring,submitting,dates,date,both_days,poll_seconds,priority,times,day_times,stopped,completed,daily_limit,presets,court,catalog,cancelling,slots,plan,orders,stats,settings,logs,runtime,ui`。slots 仅含 `date,time,remaining,selected,max_count,occupation,label,area_name,paid,locked`，用数组 index 作为立即预约引用，不导出学校标识。logs 为 `{all,success,error}` 文本。ui 为 `{visible,page,revision}`，托盘恢复/页选择时 revision 增加。closed=true 表示进程正常结束，不再轮询。托盘退出、EOF 或第二实例可能主动输出该结束消息。

动作和参数如下。

- `daily_limit` 携带当前运动 `category` 字符串和布尔值 `enabled`，仅在任务和计划停止时修改。
- `secret_reveal` 仅接受 `field` 为 hook、secret 或 token，单项响应只含 value 或 error。网页传输由桥接识别并要求本机确认。

- `snapshot`, `refresh`, `start`, `stop`, `login`, `validate_login`, `exit`, `window_close`
- `selection` 带 `date?,both_days?,poll_seconds?,monitor_start?,priority?` 和 `times?` 全局时段，或 `day` 的 `times?,priority?,independent?`。单列全选或清空传 `independent: true`，先按当前共享选择和优先级初始化两日，再退出共享模式，仅修改目标列。活动期间拒绝修改。
- `stop_day/resume_day` 带 `day`，`copy_day` 带 `source,target`，`book_now` 带 `index,date,time,court` 四项需匹配当前场次。立即预约沿用原生确认对话框。
- `plan_save/plan_preview` 带 `values`，键为 `mode,once,open_time,weekdays,offset,window,preflight,exceptions`，均为表单字符串。`plan_disable,plan_restore`。`day_rule` 带 `values` 的 `rule_day,rule_times,rule_priority,rule_rest`。
- `orders_refresh`，`orders_filter` 带 `kind` 为 `有效预约/历史预约/全部记录`，`orders_page` 带 `amount`。orders 为 `{status,kind,page,total,records,loading,cancel_message}`，records 为当前页安全字段 `date,week,time,campus,venue,status,details,cancel_key`。免费有效订单可二次确认后取消。
- `stats_refresh` 带 `days` 7 或 30，`stats_retention` 带 `days`，`stats_clear` 原生确认。stats 为 `{text,days,retention}`。任务按账号和入场日汇总，余量只取当前运动、场馆及场地模式的样本。切换账号或场馆后丢弃旧查询的显示结果。
- `settings_save` 带 `values`，键 `notifications,prewarm,stats_enabled,continuous,tomorrow_first,shared_times,auto_resume,ordered,cutoff,activated`。settings 同名键及 `hook_configured,secret_configured,channels,reminders,identity`。常规快照不返回 `hook/secret` 明文，空值保留，显式 `clear_hook/clear_secret` 才清除。
- `channels_save` 可传 `pushplus,windows,sound,email,serverchan,token,smtp,sendkey,categories,events`。SMTP 配置含 `host,port,security,username,sender,recipient,password`，安全模式限 `ssl` 或 `starttls`。空凭据保留已存值，修改邮件连接或地址需重新填写授权码。快照只返回非密码配置及 `token_configured,smtp_password_configured,sendkey_configured`。新凭据不支持明文回显。保存配置不会发送测试消息。
- `channels_clear_token` 停用 PushPlus 并清除令牌。`notification_clear_credentials` 带 `channel` 为 `email` 或 `serverchan`，仅停用并清除对应凭据。
- `settings.channels.categories` 以 `booking_success,events,fitness_reminder,preflight_failed` 为分类，分别包含 `pushplus,windows,email,serverchan` 的开关。`preflight_failed` 独立于 `events`，按账号、入场日、开抢时刻和渠道防重。
- `reminders_save` 带 `values` 的 `enabled,minutes,desktop,feishu,wechat,system,email,serverchan`。
- 顶层 `reminder_notice` 为 `null` 或当前账号仍有效的入场提醒 `{id,text}`。关闭时通过 `reminder_dismiss` 传入该组提醒的 `id`。过期的关闭请求不会清除后来新增的提醒。
- `identity_save` 带 `values` 的 `account,remember_account,auto_login`，账号备注只写不读。`identity_clear` 原生确认。
- `runtime_save` 带 `values` 的 `auto_book_on_launch,close_to_tray,startup,minimized,prevent_sleep`。启动预约默认开启，缺失时采用默认值，显式 false 保留，独立于 Windows 自启。
- `events_save` 带 `values` 的飞书事件布尔值（含 `preflight_failed`），对应 `settings.events`。`notification_test/notification_retry/notification_clear` 带 `channel` 为 `feishu/pushplus/windows/email/serverchan`，原生确认。`diagnostics` 打开学校连接诊断，`identity_official` 打开学校认证窗口。扫码和网页认证完成后轮询 `snapshot`，以 `account` 和 `settings.identity.status` 显示登录结果，无需补发 `validate_login`。

plan 表单字段扁平返回，另含 `enabled,status,preview`。orders.page 从1开始，total为过滤后记录数，每页20条。stats.retention为字符串。settings.policy_status为策略格式错误或保存结果。runtime为 `{settings,status}`，settings键对应后台选项。account是无身份的中文认证摘要，dates为两个日期字符串，day_times为日期到 `{times,priority}` 的映射，priority为 `earliest/latest`。

`plan.once_rule` 返回已保存的一次定时实际执行规则，包含触发时间 `once`、入场日偏移 `offset`、入场日 `entry`、时段 `times` 等。未设置时为 `null`。切换或编辑一次定时后，预览采用大厅对应入场日的选择。退出或更换账号时暂停原账号的计划，清空旧账号在界面中的订单、二维码、统计与提醒。

本轮开发测试不发送任何渠道测试通知、不启用真实系统设置、不真实登录/预约/取消。真实数据默认保留，测试传 `--offline` 时全部隔离临时目录且禁止 HTTP/系统改动。

停止后仍有非提交任务在途时，draining 为 true。此时 refresh 或 start 可登记一个待执行动作，queued_action 取 refresh、start 或空串。stop 可取消等待。原工作线程释放后复查账号、任务代次和退出状态，再执行待办。submitting 为 true 时不开放排队。

场馆选择使用 catalog_home、catalog_category、catalog_stadium、catalog_venue 和 catalog_apply，依次传递官方目录里的分类、场馆、项目和场地编号。订单以 cancel_key 作为会话内引用，不输出订单号、用户编号和核销信息。order_cancel 只接受当前账号可见的单条有效订单，原生二次确认后提交，随后回查。
## 羽毛球与快捷配置

`catalog_apply` 的羽毛球参数 `badminton_mode` 默认 `time`，按时段查同馆授权范围，此时可省略 area_id。`court` 需要可免费预约的具体 area_id。两种模式都从自动预约入口开始，禁用立即预约。聚合时段只返回一个候选，复查以该候选的场地和场次标识为准。

顶层 `presets` 为三个空值或标题与详情摘要。动作 `preset_save`、`preset_load` 只接受整数 index 0 至 2。内容由本机从已应用状态采集，按账号写入受保护的设置。加载后重新查询，不触发开始。

