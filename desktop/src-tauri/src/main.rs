#![cfg_attr(windows, windows_subsystem = "windows")]
#[cfg(windows)]
use std::os::windows::process::CommandExt;
use serde_json::{json, Value};
use std::{env, io::{BufRead,BufReader,Write},
    process::{Command,Stdio}, sync::mpsc, time::Duration};
use tauri::{Manager,WebviewWindow};

type Reply=Result<Value,String>;
type Job=(Value,Option<mpsc::Sender<Reply>>);
struct Link { tx:mpsc::Sender<Job>, verify:bool }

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
    if window.label()!="main" {return Err("窗口无效".into())}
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
        let _ = link.tx.send((json!({"action":"window_close"}), None));
        return Ok(json!(true));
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
    tauri::async_runtime::spawn_blocking(move||rx.recv()).await.map_err(|_|"请求中断")?
        .map_err(|_|"本机服务已退出")?
}

fn serve(window:WebviewWindow,rx:mpsc::Receiver<Job>,verify:bool)->Result<(),Box<dyn std::error::Error>> {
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
    let mut child=cmd.spawn()?;
    let mut input=child.stdin.take().unwrap();
    let mut output=BufReader::new(child.stdout.take().unwrap());
    let mut revision=None;
    loop {
        let (payload,reply)=match rx.recv_timeout(Duration::from_millis(1000)){
            Ok(job)=>job,
            Err(mpsc::RecvTimeoutError::Timeout)=>(json!({"action":"snapshot"}),None),
            Err(_)=>break
        };
        let mut line=String::new();
        if writeln!(input,"{}",payload).is_err() || output.read_line(&mut line)?==0 {
            if !child.wait()?.success(){return Err("backend failed".into())}
            break
        }
        let mut state:Value=serde_json::from_str(&line)?;
        if state["closed"]==true {
            if let Some(tx)=reply {let _=tx.send(Ok(state));}
            break
        }
        if verify {
            state["verify"]=json!(true);
            #[cfg(target_os="macos")]
            if env::var_os("FITNESS_SCREENSHOTS").is_some() {state["screenshots"]=json!(true);}
        }
        else if let Some(visible)=state["ui"]["visible"].as_bool(){
            let current=(visible,state["ui"]["revision"].as_u64());
            if revision!=Some(current){
                if visible {window.show()?;window.unminimize()?;window.set_focus()?;}
                else {window.hide()?;}
                revision=Some(current);
            }
        }
        if let Some(tx)=reply {let _=tx.send(Ok(state));}
    }
    drop(input);
    child.wait()?;
    window.app_handle().exit(0);
    Ok(())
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
    if env::args().nth(1).as_deref()==Some("--official-login") {return official_login()}
    let verify=env::args().nth(1).as_deref()==Some("--verify");
    let (tx,rx)=mpsc::channel::<Job>();
    #[cfg(target_os="macos")]
    let events=tx.clone();
    let builder=tauri::Builder::default()
        .manage(Link{tx:tx.clone(),verify})
        .invoke_handler(tauri::generate_handler![request])
        .setup(move|app|{
            let window=app.get_webview_window("main").unwrap();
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
                if serve(window.clone(),rx,verify).is_err(){
                    if verify {window.app_handle().exit(2);}
                    else {let _=window.show();let _=window.set_focus();}
                }
            });
            Ok(())
        })
        .on_window_event(move|_,event|{
            if let tauri::WindowEvent::CloseRequested{api,..}=event {
                if tx.send((json!({"action":"window_close"}),None)).is_ok(){api.prevent_close();}
            }
        });
    #[cfg(windows)]
    builder.run(tauri::generate_context!()).expect("desktop runtime");
    #[cfg(target_os="macos")]
    builder.build(tauri::generate_context!()).expect("desktop runtime").run(move |_,event| {
        match event {
            tauri::RunEvent::Reopen { .. } => {
                let _=events.send((json!({"action":"app_activate"}),None));
            }
            // Programmatic exit after the controller drains has a numeric code.
            tauri::RunEvent::ExitRequested { code: None, api, .. } => {
                if events.send((json!({"action":"app_exit"}),None)).is_ok() {api.prevent_exit();}
            }
            _ => {}
        }
    });
}

