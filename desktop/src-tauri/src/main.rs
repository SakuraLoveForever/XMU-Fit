#![cfg_attr(windows, windows_subsystem = "windows")]
#[cfg(windows)]
use std::os::windows::process::CommandExt;
use serde_json::{json, Value};
use std::{env, io::{BufRead,BufReader,Write},
    path::{Path,PathBuf},
    process::{Command,Stdio},
    sync::{Arc, Condvar, Mutex, atomic::{AtomicBool, Ordering}, mpsc},
    time::{Duration, Instant}};
use tauri::{Manager,WebviewWindow};

type Reply=Result<Value,String>;
type Job=(Value,Option<mpsc::Sender<Reply>>);
struct Link { tx:mpsc::Sender<Job>, verify:bool, skip:Arc<AtomicBool>, agreement:Arc<AgreementGate> }

fn agreement_version() -> String {
    let document: Value = serde_json::from_str(include_str!("../../agreement.json")).expect("agreement document");
    document["version"].as_str().expect("agreement version").to_owned()
}

fn agreement_file() -> Result<PathBuf,String> {
    // Match the controller's per-user directory. Existing isolated macOS web
    // checks must also keep their consent record inside the temporary profile.
    #[cfg(target_os="macos")]
    if env::var("FITNESS_OFFLINE_STORAGE").as_deref() == Ok("1") {
        if let Some(folder) = env::var_os("FITNESS_WEB_TEST_DIR") {
            let root = PathBuf::from(folder);
            if !root.is_absolute() || !root.is_dir() { return Err("验收目录必须是已存在的绝对路径".into()); }
            return Ok(root.join("agreement.json"));
        }
    }
    if let Some(base) = env::var_os("LOCALAPPDATA").filter(|value| !value.is_empty()) {
        return Ok(PathBuf::from(base).join("Fitness/agreement.json"));
    }
    #[cfg(target_os="macos")]
    let suffix = "Library/Application Support/Fitness/agreement.json";
    #[cfg(not(target_os="macos"))]
    let suffix = "Fitness/agreement.json";
    env::var_os(if cfg!(windows) { "USERPROFILE" } else { "HOME" })
        .map(|home| PathBuf::from(home).join(suffix))
        .ok_or_else(|| "无法确定当前用户的数据目录".into())
}

fn agreement_saved(path: &Path) -> bool {
    std::fs::read(path).ok()
        .and_then(|bytes| serde_json::from_slice::<Value>(&bytes).ok())
        .map(|record| {
            // Windows remembers the user's one-time consent across application
            // and document updates, including records written by v1.1.27.
            #[cfg(windows)]
            return record["accepted"] == true && record["version"].as_str().map(|version| !version.trim().is_empty()).unwrap_or(false);
            #[cfg(not(windows))]
            { record["version"] == agreement_version() && record["accepted"] == true }
        })
        .unwrap_or(false)
}

struct AgreementGate {
    accepted: AtomicBool,
    file: Mutex<Option<PathBuf>>,
    ready: Condvar,
}

impl AgreementGate {
    fn new(verify: bool) -> Self {
        Self { accepted: AtomicBool::new(verify), file: Mutex::new(None), ready: Condvar::new() }
    }

    fn configure(&self, file: Option<PathBuf>) {
        let accepted = file.as_deref().map(agreement_saved).unwrap_or(false);
        *self.file.lock().unwrap_or_else(|error| error.into_inner()) = file;
        self.accepted.store(accepted, Ordering::SeqCst);
    }

    fn is_accepted(&self) -> bool { self.accepted.load(Ordering::SeqCst) }

    fn accept(&self, version: &str) -> Result<(),String> {
        if version != agreement_version() { return Err("协议版本已更新，请重新阅读并同意".into()); }
        let file = self.file.lock().map_err(|_| "无法保存协议确认，请退出后重试")?;
        let path = file.as_ref().ok_or("无法确定协议确认的保存位置")?;
        let parent = path.parent().ok_or("协议确认保存位置无效")?;
        std::fs::create_dir_all(parent).map_err(|_| "无法创建协议确认目录，请检查权限")?;
        let mut record = std::fs::File::create(path).map_err(|_| "无法保存协议确认，请检查权限后重试")?;
        let data = json!({"version":version,"accepted":true});
        record.write_all(data.to_string().as_bytes()).and_then(|_| record.sync_all())
            .map_err(|_| "无法保存协议确认，请检查磁盘空间或权限后重试")?;
        self.accepted.store(true, Ordering::SeqCst);
        self.ready.notify_all();
        Ok(())
    }

    fn wait(&self) {
        let mut file = self.file.lock().unwrap_or_else(|error| error.into_inner());
        while !self.is_accepted() {
            file = self.ready.wait(file).unwrap_or_else(|error| error.into_inner());
        }
    }
}

fn offline_backend_trace(_message: &str) {
    #[cfg(target_os="macos")]
    if env::var_os("FITNESS_WEB_TEST_DIR").is_some()
        && env::var("FITNESS_OFFLINE_STORAGE").as_deref() == Ok("1") {
        eprintln!("Fitness backend lifecycle: {_message}");
    }
}

fn backend_output(stdout: impl std::io::Read + Send + 'static) -> mpsc::Receiver<String> {
    let (tx, rx) = mpsc::sync_channel(1);
    std::thread::spawn(move || {
        let mut output = BufReader::new(stdout);
        loop {
            let mut line = String::new();
            match output.read_line(&mut line) {
                Ok(read) if read > 0 => if tx.send(line).is_err() { break; },
                _ => break,
            }
        }
    });
    rx
}

fn exchange_backend_state(input: &mut impl Write, output: &mpsc::Receiver<String>, payload: &Value) -> Option<Value> {
    let written = writeln!(input, "{}", payload).is_ok();
    let line = if written {
        output.recv().ok()?
    } else {
        // An external web/menu exit may leave its final closed state in stdout
        // after stdin has closed. Bound this drain and accept only explicit exit.
        offline_backend_trace("request pipe closed; checking final state");
        output.recv_timeout(Duration::from_millis(500)).ok()?
    };
    let state: Value = serde_json::from_str(&line).ok()?;
    if written || state["closed"] == true { Some(state) } else { None }
}

fn pct_encode(s: &str) -> String {
    let mut out = String::with_capacity(s.len() * 2);
    for b in s.bytes() {
        if b.is_ascii_alphanumeric() || matches!(b, b'-' | b'_' | b'.' | b'~') {
            out.push(b as char);
        } else {
            out.push_str(&format!("%{:02X}", b));
        }
    }
    out
}

fn spawn_overlay(app: &tauri::AppHandle, label: &str, url: &str, w: f64, h: f64) -> Option<WebviewWindow> {
    if let Some(existing) = app.get_webview_window(label) {
        let _ = existing.destroy();
    }
    let mut builder = tauri::WebviewWindowBuilder::new(
        app,
        label,
        tauri::WebviewUrl::App(url.into()),
    )
    .title("")
    .inner_size(w, h)
    .center()
    .decorations(false)
    .resizable(false)
    .always_on_top(true)
    .skip_taskbar(true)
    .shadow(false)
    .visible(true)
    .transparent(true)
    .background_color(tauri::window::Color(0, 0, 0, 0));
    #[cfg(windows)]
    {
        builder = builder.no_redirection_bitmap(true);
    }
    builder.build().ok()
}

fn wait_interruptible(total: Duration, skip: &AtomicBool) {
    let start = Instant::now();
    while start.elapsed() < total {
        if skip.load(Ordering::SeqCst) {
            break;
        }
        let rem = total.saturating_sub(start.elapsed());
        std::thread::sleep(rem.min(Duration::from_millis(25)));
    }
}

#[cfg(target_os="macos")]
async fn snapshot(window: WebviewWindow, name: &str) -> Reply {
    use std::ffi::{c_char, c_void, CString};
    extern "C" { fn fitness_snapshot(view: *mut c_void, path: *const c_char); }
    if !matches!(name, "home" | "plan" | "queue" | "orders" | "stats" | "logs" |
        "policy" | "notifications" | "reminders" | "account") {
        return Err("Invalid snapshot name".into());
    }
    let folder = env::var_os("FITNESS_SCREENSHOTS").ok_or("No screenshot directory")?;
    let file = std::path::PathBuf::from(folder).join(format!("{name}.png"));
    let path = CString::new(file.to_str().ok_or("Invalid path")?).map_err(|_| "Invalid path")?;
    window.with_webview(move |view| {
        // The helper copies the path and requests an asynchronous snapshot on the UI thread.
        unsafe { fitness_snapshot(view.inner(), path.as_ptr()); }
    }).map_err(|e| e.to_string())?;
    tauri::async_runtime::spawn_blocking(move || {
        for _ in 0..100 {
            if file.is_file() { return Ok(json!(true)); }
            std::thread::sleep(Duration::from_millis(50));
        }
        Err(format!("WebKit snapshot timed out: {}", file.display()))
    }).await.map_err(|_| "Screenshot task interrupted")?
}

#[tauri::command]
async fn request(window:WebviewWindow,link:tauri::State<'_,Link>,payload:Value)->Reply{
    if matches!(window.label(), "splash" | "tray-wake") {
        if payload["action"]=="splash_skip" {
            link.skip.store(true, Ordering::SeqCst);
            return Ok(json!(true));
        }
        if payload["action"]=="win_drag" {
            let _ = window.start_dragging();
            return Ok(json!(true));
        }
        return Err("窗口无效".into());
    }
    if window.label()!="main" {return Err("窗口无效".into())}
    if payload["action"]=="agreement_status" {
        return Ok(json!(link.agreement.is_accepted()));
    }
    if payload["action"]=="agreement_accept" {
        link.agreement.accept(payload["version"].as_str().ok_or("缺少协议版本")?)?;
        return Ok(json!(true));
    }
    if payload["action"]=="agreement_decline" {
        if link.agreement.is_accepted() { return Err("协议已确认，请使用软件退出功能结束任务".into()); }
        window.app_handle().exit(0);
        return Ok(json!(true));
    }
    #[cfg(target_os="macos")]
    if link.verify && payload["action"]=="verify_snapshot" {
        return snapshot(window, payload["name"].as_str().ok_or("Missing name")?).await;
    }
    if payload["action"]=="win_drag" {
        let _ = window.start_dragging();
        return Ok(json!(true));
    }
    if payload["action"]=="win_minimize" {
        let _ = window.minimize();
        return Ok(json!(true));
    }
    if payload["action"]=="win_maximize" {
        if window.is_maximized().unwrap_or(false) { let _ = window.unmaximize(); }
        else { let _ = window.maximize(); }
        return Ok(json!(true));
    }
    if payload["action"]=="win_close" {
        if !link.agreement.is_accepted() {
            window.app_handle().exit(0);
            return Ok(json!(true));
        }
        let _ = link.tx.send((json!({"action":"window_close"}), None));
        return Ok(json!(true));
    }
    if !link.agreement.is_accepted() {
        return Err("请先阅读并同意软件使用协议与免责声明".into());
    }
    if payload["action"]=="verify_size" && link.verify {
        let size=if payload["standard"]==true {(1080.,800.)} else if payload["compact"]==true {(660.,620.)}else{(860.,760.)};
        #[cfg(windows)]
        let zoom=if env::args().nth(2).as_deref()==Some("150"){1.5}else{1.0};
        #[cfg(target_os="macos")]
        let zoom = 0.75;
        eprintln!("Checking layout at {:?} CSS pixels, zoom {}",size,zoom);
        window.set_zoom(zoom).map_err(|_|"无法缩放")?;
        window.set_size(tauri::LogicalSize::new(size.0*zoom,size.1*zoom)).map_err(|_|"无法调整尺寸")?;
        return Ok(json!(true))
    }
    if payload["action"]=="verify_result" && link.verify {
        // Only the isolated harness writes reports, never production data.
        std::fs::write(env::temp_dir().join(format!("fitness-{}.json",std::process::id())),payload["report"].to_string()).map_err(|_|"报告写入失败")?;
        return Ok(json!(true))
    }
    let (tx,rx)=mpsc::channel();
    link.tx.send((payload,Some(tx))).map_err(|_|"本机服务已断开，请退出后重新启动")?;
    let reply=tauri::async_runtime::spawn_blocking(move||rx.recv()).await.map_err(|_|"请求中断")?;
    reply.map_err(|_|"本机服务已退出")?
}

fn serve(
    window:WebviewWindow,
    rx:mpsc::Receiver<Job>,
    verify:bool,
    mut splash:Option<WebviewWindow>,
    boot_start:Instant,
    skip:Arc<AtomicBool>,
)->Result<(),Box<dyn std::error::Error>> {
    let exe=env::current_exe()?;
    #[cfg(windows)]
    let mut cmd = {
        // Resolve only beside this binary. A broken install must never run a parent checkout.
        let root=exe.parent().ok_or("backend missing")?.join("runtime");
        let mut cmd=Command::new(root.join("python/python.exe"));
        cmd.current_dir(&root).args(["-E","-s","-B","-X","utf8","-u","desktop_bridge.py"])
            .env_remove("PYTHONHOME").env_remove("PYTHONPATH").env_remove("__PYVENV_LAUNCHER__")
            .env_remove("TCL_LIBRARY").env_remove("TK_LIBRARY")
            .env("PYTHONNOUSERSITE","1").env("PYTHONDONTWRITEBYTECODE","1")
            .creation_flags(0x08000000);
        cmd
    };
    #[cfg(target_os="macos")]
    let mut cmd = {
        let root=exe.parent().ok_or("backend missing")?.join("../Resources/backend");
        let mut cmd=Command::new(root.join("controller"));
        cmd.current_dir(root);
        cmd
    };
    cmd.env("FITNESS_DESKTOP_EXE",&exe).env("FITNESS_VERSION",env!("CARGO_PKG_VERSION"))
       .stdin(Stdio::piped()).stdout(Stdio::piped())
       .stderr(if verify {Stdio::inherit()} else {Stdio::null()});
    if verify {cmd.arg("--offline");}
    let mut revision: Option<(bool, Option<u64>)>=None;
    let mut restarts = 0u32;
    let mut started_at: Option<Instant> = None;
    let mut quiet_restart = false;
    'backend: loop {
        let mut child = match cmd.spawn() {
            Ok(child) => child,
            Err(error) => {
                restarts += 1;
                if verify || restarts > 5 { return Err(error.into()); }
                std::thread::sleep(Duration::from_millis(500));
                continue 'backend;
            }
        };
        offline_backend_trace(if quiet_restart { "restarted" } else { "started" });
        let mut input=child.stdin.take().unwrap();
        let output=backend_output(child.stdout.take().unwrap());
        if started_at.map(|at| at.elapsed() > Duration::from_secs(60)).unwrap_or(true) {
            restarts = 0;
        }
        started_at = Some(Instant::now());
        loop {
        let wait_ms = if matches!(revision, Some((false, _))) { 250 } else { 1000 };
        let (payload,reply)=match rx.recv_timeout(Duration::from_millis(wait_ms)){
            Ok(job)=>job,
            Err(mpsc::RecvTimeoutError::Timeout)=>(json!({"action":"snapshot"}),None),
            Err(_)=>{
                drop(input);
                let _=child.wait();
                window.app_handle().exit(0);
                return Ok(());
            }
        };
        let state = exchange_backend_state(&mut input, &output, &payload);
        let Some(mut state) = state else {
            offline_backend_trace("response unavailable");
            if let Some(tx)=reply { let _=tx.send(Ok(json!({"error":"本机服务异常退出，正在自动恢复"}))); }
            let _=child.kill();
            let _=child.wait();
            if verify { return Err("backend failed".into()); }
            restarts += 1;
            if restarts > 5 { return Err("backend failed repeatedly".into()); }
            std::thread::sleep(Duration::from_millis(600));
            revision = None;
            quiet_restart = true;
            continue 'backend;
        };
        if state["closed"]==true {
            offline_backend_trace("closed acknowledged; exiting desktop");
            if let Some(sp)=splash.take() { let _=sp.destroy(); }
            if let Some(tx)=reply {let _=tx.send(Ok(state));}
            drop(input);
            let _=child.wait();
            window.app_handle().exit(0);
            return Ok(());
        }
        if verify {
            state["verify"]=json!(true);
            #[cfg(target_os="macos")]
            if env::var_os("FITNESS_SCREENSHOTS").is_some() {state["screenshots"]=json!(true);}
        }
        else if let Some(visible)=state["ui"]["visible"].as_bool(){
            let current=(visible,state["ui"]["revision"].as_u64());
            if revision!=Some(current){
                if quiet_restart {
                    quiet_restart = false;
                    revision = Some(current);
                } else {
                let prev = revision;
                revision = Some(current);
                if visible {
                    if prev.is_none() {
                        if let Some(sp) = splash.take() {
                            let min_dur = Duration::from_millis(1220);
                            if boot_start.elapsed() < min_dur {
                                wait_interruptible(min_dur.saturating_sub(boot_start.elapsed()), &skip);
                            }
                            if !skip.load(Ordering::SeqCst) {
                                let _ = sp.eval("window.__splashReady && window.__splashReady()");
                                wait_interruptible(Duration::from_millis(240), &skip);
                            }
                            let _ = window.eval("window.__prepareUnfold && window.__prepareUnfold('boot')");
                            window.show()?;window.unminimize()?;window.set_focus()?;
                            std::thread::sleep(Duration::from_millis(75));
                            let _ = sp.destroy();
                        } else {
                            window.show()?;window.unminimize()?;window.set_focus()?;
                        }
                    } else {
                        let prev_visible = prev.map(|p| p.0).unwrap_or(false);
                        let from_tray = !prev_visible || window.is_minimized().unwrap_or(false);
                        if from_tray {
                            skip.store(false, Ordering::SeqCst);
                            let page = state["ui"]["page"].as_str().unwrap_or("预约大厅");
                            let queue_active = state["queue"]["running"] == true
                                || state["queue"]["paused"] == true
                                || state["queue"]["busy"] == true;
                            let monitoring = state["monitoring"] == true;
                            let submitting = state["submitting"] == true;
                            let is_live = queue_active || monitoring || submitting;
                            let status_tag = if queue_active {
                                if state["queue"]["paused"] == true { "QUEUE PAUSED" } else { "QUEUE ACTIVE" }
                            } else if monitoring {
                                "SCANNING"
                            } else if submitting {
                                "BOOKING"
                            } else {
                                "STANDBY READY"
                            };
                            let tray_url = format!(
                                "splash.html?mode=tray&page={}&status={}&live={}",
                                pct_encode(page),
                                pct_encode(status_tag),
                                if is_live { "1" } else { "0" }
                            );
                            if let Some(tw) = spawn_overlay(window.app_handle(), "tray-wake", &tray_url, 500., 280.) {
                                wait_interruptible(Duration::from_millis(560), &skip);
                                if skip.load(Ordering::SeqCst) {
                                    let _ = tw.eval("window.__trayBurst && window.__trayBurst()");
                                }
                                let _ = window.eval("window.__prepareUnfold && window.__prepareUnfold('tray')");
                                window.show()?;window.unminimize()?;window.set_focus()?;
                                std::thread::sleep(Duration::from_millis(90));
                                let _ = tw.destroy();
                            } else {
                                window.show()?;window.unminimize()?;window.set_focus()?;
                            }
                        } else {
                            let _ = window.eval("window.__prepareUnfold && window.__prepareUnfold('tray')");
                            window.show()?;window.unminimize()?;window.set_focus()?;
                        }
                    }
                } else {
                    if let Some(sp) = splash.take() { let _ = sp.destroy(); }
                    window.hide()?;
                }
                }
            }
        }
        if let Some(tx)=reply {let _=tx.send(Ok(state));}
    }
    }
}
// Isolated school window: no desktop commands, callback only via parent pipe.
fn official_login() {
    let mut context = tauri::generate_context!();
    context.config_mut().app.windows.clear();
    tauri::Builder::default().setup(|app| {
        let handle = app.handle().clone();
        let start = "https://ids.xmu.edu.cn/authserver/login?service=https%3A%2F%2Fxdty.xmu.edu.cn%2Fbdlp_h5_fitness_test%2Fpublic%2Findex.php%2Findex%2Flogin%2FxmLogin";
        tauri::WebviewWindowBuilder::new(app, "school", tauri::WebviewUrl::External(start.parse()?))
            .title("厦门大学统一身份认证 · 登录后自动返回").inner_size(980., 720.)
            .incognito(true)
            .on_navigation(move |url| {
                if url.scheme() != "https" || url.port().is_some() || !url.username().is_empty() || url.password().is_some() { return false; }
                let host = url.host_str().unwrap_or_default();
                if host == "xdty.xmu.edu.cn" && url.path() == "/bdlp_h5_fitness_test/view/main/login/xdLogin.html" {
                    if url.as_str().len() <= 16384 {
                        let _ = writeln!(std::io::stdout(), "{}", url);
                    }
                    handle.exit(0);
                    return false;
                }
                host.ends_with(".xmu.edu.cn")
            }).build()?;
        Ok(())
    }).run(context).expect("school window");
}

fn main(){
    if env::args().nth(1).as_deref()==Some("--official-login") {
        if agreement_file().map(|path| agreement_saved(&path)).unwrap_or(false) { official_login(); }
        return;
    }
    let verify=env::args().nth(1).as_deref()==Some("--verify");
    let (tx,rx)=mpsc::channel::<Job>();
    let skip=Arc::new(AtomicBool::new(false));
    let skip_serve=skip.clone();
    let agreement=Arc::new(AgreementGate::new(verify));
    let agreement_setup=agreement.clone();
    let agreement_events=agreement.clone();
    #[cfg(target_os="macos")]
    let agreement_run=agreement.clone();
    #[cfg(target_os="macos")]
    let events=tx.clone();
    let builder=tauri::Builder::default()
        .manage(Link{tx:tx.clone(),verify,skip,agreement})
        .invoke_handler(tauri::generate_handler![request])
        .setup(move|app|{
            let window=app.get_webview_window("main").unwrap();
            if !verify { agreement_setup.configure(agreement_file().ok()); }
            let agreed = agreement_setup.is_accepted();
            let boot_start=Instant::now();
            let splash = if !verify && (cfg!(windows) || agreed) {
                let mut splash_url = format!("splash.html?mode=boot&ver=v{}", env!("CARGO_PKG_VERSION"));
                if cfg!(windows) && !agreed { splash_url.push_str("&agreement=required"); }
                spawn_overlay(app.handle(), "splash", &splash_url, 440., 380.)
            } else {
                None
            };
            #[cfg(not(windows))]
            if !agreed {
                window.show()?;
                window.unminimize()?;
                window.set_focus()?;
            }
            // WKWebView throttles timers in hidden windows. Exercise an active
            // WebKit view on the isolated runner, using only synthetic data.
            #[cfg(target_os="macos")]
            if verify {
                // Fit all three CSS viewports on the hosted 720p display.
                // Remove the title bar only for this test window.
                window.set_min_size(Some(tauri::LogicalSize::new(320., 240.)))?;
                window.set_decorations(false)?;
                window.show()?;
                window.set_focus()?;
            }
            std::thread::spawn(move||{
                #[cfg(windows)]
                let splash = {
                    let mut splash = splash;
                    if !agreed {
                        // Finish the original boot animation before showing the
                        // agreement. This thread never starts the backend until
                        // consent has been saved. Taking the overlay also avoids
                        // playing it a second time after the user accepts.
                        if let Some(sp) = splash.take() {
                            let min_dur = Duration::from_millis(1220);
                            wait_interruptible(min_dur.saturating_sub(boot_start.elapsed()), &skip_serve);
                            if !skip_serve.load(Ordering::SeqCst) {
                                let _ = sp.eval("window.__splashReady && window.__splashReady()");
                                wait_interruptible(Duration::from_millis(240), &skip_serve);
                            }
                            let _ = window.show();let _ = window.unminimize();let _ = window.set_focus();
                            std::thread::sleep(Duration::from_millis(75));
                            let _ = sp.destroy();
                        } else {
                            // A failed overlay must still leave a usable
                            // agreement window with its normal exit control.
                            let _ = window.show();let _ = window.unminimize();let _ = window.set_focus();
                        }
                    }
                    splash
                };
                agreement_setup.wait();
                if serve(window.clone(),rx,verify,splash,boot_start,skip_serve).is_err(){
                    if verify {window.app_handle().exit(2);}
                    else {let _=window.show();let _=window.set_focus();}
                }
            });
            Ok(())
        })
        .on_window_event(move|window,event|{
            if window.label()=="main" {
                if let tauri::WindowEvent::CloseRequested{api,..}=event {
                    if !agreement_events.is_accepted() {
                        window.app_handle().exit(0);
                        return;
                    }
                    if tx.send((json!({"action":"window_close"}),None)).is_ok(){api.prevent_close();}
                }
            }
        });
    #[cfg(windows)]
    builder.run(tauri::generate_context!()).expect("desktop runtime");
    #[cfg(target_os="macos")]
    builder.build(tauri::generate_context!()).expect("desktop runtime").run(move |app,event| {
        match event {
            tauri::RunEvent::Reopen { .. } => {
                if agreement_run.is_accepted() {
                    let _=events.send((json!({"action":"app_activate"}),None));
                } else if let Some(window) = app.get_webview_window("main") {
                    let _=window.show();let _=window.unminimize();let _=window.set_focus();
                }
            }
            // Programmatic exit after the controller drains has a numeric code.
            tauri::RunEvent::ExitRequested { code: None, api, .. } => {
                if agreement_run.is_accepted() && events.send((json!({"action":"app_exit"}),None)).is_ok() {api.prevent_exit();}
            }
            _ => {}
        }
    });
}

#[cfg(test)]
mod agreement_tests {
    use super::*;

    struct Profile(PathBuf);

    impl Profile {
        fn new() -> Self {
            static NEXT_PROFILE: std::sync::atomic::AtomicUsize = std::sync::atomic::AtomicUsize::new(0);
            let unique = NEXT_PROFILE.fetch_add(1, Ordering::Relaxed);
            let stamp = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).unwrap().as_nanos();
            let path = env::temp_dir().join(format!("fitness-agreement-{}-{stamp}-{unique}",std::process::id()));
            std::fs::create_dir(&path).unwrap();
            Self(path)
        }
        fn file(&self) -> PathBuf { self.0.join("agreement.json") }
    }

    impl Drop for Profile {
        fn drop(&mut self) { let _ = std::fs::remove_dir_all(&self.0); }
    }

    #[test]
    fn first_launch_and_invalid_records_require_consent() {
        let profile = Profile::new();
        assert!(!agreement_saved(&profile.file()));
        for record in ["invalid", "{}", "{\"version\":\"1.0\",\"accepted\":false}", "{\"version\":\"1.0\",\"accepted\":\"true\"}", "{\"accepted\":true}", "{\"version\":\"\",\"accepted\":true}"] {
            std::fs::write(profile.file(),record).unwrap();
            let gate = AgreementGate::new(false);
            gate.configure(Some(profile.file()));
            assert!(!gate.is_accepted());
        }
    }

    #[cfg(windows)]
    #[test]
    fn acceptance_from_previous_document_versions_survives_updates() {
        let profile = Profile::new();
        for version in ["0.9", "1.0", "future-document-version"] {
            let record = json!({"version":version,"accepted":true}).to_string();
            std::fs::write(profile.file(),&record).unwrap();
            let gate = AgreementGate::new(false);
            gate.configure(Some(profile.file()));
            assert!(gate.is_accepted());
            gate.wait();
            assert_eq!(std::fs::read_to_string(profile.file()).unwrap(),record);
        }
    }

    #[cfg(not(windows))]
    #[test]
    fn old_document_versions_still_require_consent_on_other_platforms() {
        let profile = Profile::new();
        std::fs::write(profile.file(),"{\"version\":\"0.9\",\"accepted\":true}").unwrap();
        assert!(!agreement_saved(&profile.file()));
    }

    #[test]
    fn current_acceptance_is_saved_and_reused_on_next_launch() {
        let profile = Profile::new();
        let gate = AgreementGate::new(false);
        gate.configure(Some(profile.file()));
        gate.accept(&agreement_version()).unwrap();
        assert!(gate.is_accepted());
        assert!(agreement_saved(&profile.file()));
        let next = AgreementGate::new(false);
        next.configure(Some(profile.file()));
        assert!(next.is_accepted());
    }

    #[test]
    fn wrong_version_and_write_failure_keep_backend_blocked() {
        let profile = Profile::new();
        let gate = AgreementGate::new(false);
        gate.configure(Some(profile.file()));
        assert!(gate.accept("outdated").is_err());
        assert!(!profile.file().exists());
        assert!(!gate.is_accepted());
        std::fs::create_dir(profile.file()).unwrap();
        assert!(gate.accept(&agreement_version()).is_err());
        assert!(!gate.is_accepted());
        let unavailable = AgreementGate::new(false);
        assert!(unavailable.accept(&agreement_version()).is_err());
        assert!(!unavailable.is_accepted());
    }

    #[test]
    fn backend_waits_until_successfully_persisted_consent() {
        let profile = Profile::new();
        let gate = Arc::new(AgreementGate::new(false));
        gate.configure(Some(profile.file()));
        let waiting = gate.clone();
        let (tx,rx) = mpsc::channel();
        let thread = std::thread::spawn(move || { waiting.wait(); tx.send(()).unwrap(); });
        assert!(rx.recv_timeout(Duration::from_millis(100)).is_err());
        assert!(gate.accept("outdated").is_err());
        assert!(rx.recv_timeout(Duration::from_millis(100)).is_err());
        gate.accept(&agreement_version()).unwrap();
        rx.recv_timeout(Duration::from_secs(2)).unwrap();
        thread.join().unwrap();
    }

    #[test]
    fn isolated_verify_does_not_read_or_write_consent() {
        let gate = AgreementGate::new(true);
        assert!(gate.is_accepted());
        gate.wait();
        assert!(gate.file.lock().unwrap().is_none());
    }
}

#[cfg(test)]
mod backend_transport_tests {
    use super::*;
    use std::io::{self, Cursor};

    struct ClosedInput;

    impl Write for ClosedInput {
        fn write(&mut self, _: &[u8]) -> io::Result<usize> {
            Err(io::Error::new(io::ErrorKind::BrokenPipe, "fixture stdin closed"))
        }
        fn flush(&mut self) -> io::Result<()> { Ok(()) }
    }

    #[test]
    fn legacy_write_short_circuit_leaves_final_closed_unread() {
        let mut input = ClosedInput;
        let mut output = Cursor::new(b"{\"closed\":true}\n");
        let mut line = String::new();
        let received = writeln!(input, "snapshot").is_ok()
            && matches!(output.read_line(&mut line), Ok(read) if read > 0);
        assert!(!received);
        assert!(line.is_empty());
        output.read_line(&mut line).unwrap();
        assert_eq!(serde_json::from_str::<Value>(&line).unwrap()["closed"], true);
    }

    #[test]
    fn broken_stdin_accepts_explicit_final_closed() {
        let output = backend_output(Cursor::new(b"{\"closed\":true}\n"));
        let state = exchange_backend_state(&mut ClosedInput, &output, &json!({"action":"snapshot"}));
        assert_eq!(state, Some(json!({"closed":true})));
    }

    #[test]
    fn broken_stdin_does_not_accept_other_states_or_invalid_json() {
        for line in ["{}", "{\"closed\":false}", "{\"closed\":\"true\"}", "null", "invalid"] {
            let (tx, output) = mpsc::channel();
            tx.send(line.to_owned()).unwrap();
            assert!(exchange_backend_state(&mut ClosedInput, &output, &json!({"action":"snapshot"})).is_none());
        }
    }

    #[test]
    fn broken_stdin_without_final_output_is_bounded() {
        let (_tx, output) = mpsc::channel();
        let started = Instant::now();
        assert!(exchange_backend_state(&mut ClosedInput, &output, &json!({"action":"snapshot"})).is_none());
        assert!(started.elapsed() < Duration::from_secs(3));
    }

    #[test]
    fn normal_response_preserves_request_and_writes_it_once() {
        let output = backend_output(Cursor::new(b"{\"ui\":{\"visible\":true}}\n"));
        let payload = json!({"action":"snapshot"});
        let mut input = Vec::new();
        assert_eq!(exchange_backend_state(&mut input, &output, &payload), Some(json!({"ui":{"visible":true}})));
        assert_eq!(String::from_utf8(input).unwrap(), format!("{payload}\n"));
    }

    #[test]
    fn eof_without_closed_requests_existing_recovery() {
        let output = backend_output(Cursor::new(b""));
        assert!(exchange_backend_state(&mut Vec::new(), &output, &json!({"action":"snapshot"})).is_none());
    }

    #[test]
    fn malformed_normal_response_requests_existing_recovery() {
        let output = backend_output(Cursor::new(b"invalid\n"));
        assert!(exchange_backend_state(&mut Vec::new(), &output, &json!({"action":"snapshot"})).is_none());
    }
}
