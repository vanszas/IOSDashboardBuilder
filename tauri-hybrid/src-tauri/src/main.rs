#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

use std::net::{SocketAddr, TcpStream};
use std::path::PathBuf;
use std::process::{Child, Command};
use std::sync::Mutex;
use std::time::{Duration, Instant};
use tauri::Manager;

struct SidecarState(Mutex<Option<Child>>);

fn backend_ready() -> bool {
    let addr: SocketAddr = "127.0.0.1:8765".parse().unwrap();
    TcpStream::connect_timeout(&addr, Duration::from_millis(250)).is_ok()
}

fn spawn_python_sidecar() -> Option<Child> {
    if backend_ready() {
        return None;
    }
    let root = PathBuf::from(r"D:\Debugger");
    let py = root.join(r".venv\Scripts\pythonw.exe");
    let py_fallback = root.join(r".venv\Scripts\python.exe");
    let exe = if py.exists() { py } else { py_fallback };
    let script = root.join("app.py");
    if !exe.exists() || !script.exists() {
        return None;
    }
    let mut cmd = Command::new(exe);
    cmd.current_dir(&root)
        .env("IOSDASHBOARD_HEADLESS", "1")
        .arg(script);
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        cmd.creation_flags(0x08000000); // CREATE_NO_WINDOW
    }
    let child = cmd.spawn().ok()?;
    let deadline = Instant::now() + Duration::from_secs(12);
    while Instant::now() < deadline {
        if backend_ready() {
            break;
        }
        std::thread::sleep(Duration::from_millis(200));
    }
    Some(child)
}

fn main() {
    let child = spawn_python_sidecar();
    tauri::Builder::default()
        .manage(SidecarState(Mutex::new(child)))
        .setup(|app| {
            let win = app.get_webview_window("main");
            if let Some(w) = win {
                let _ = w.eval("window.location.replace('http://127.0.0.1:8765/');");
            }
            Ok(())
        })
        .on_window_event(|window, event| {
            if let tauri::WindowEvent::CloseRequested { .. } = event {
                let state = window.state::<SidecarState>();
                if let Ok(mut guard) = state.0.lock() {
                    if let Some(mut c) = guard.take() {
                        let _ = c.kill();
                    }
                };
            }
        })
        .run(tauri::generate_context!())
        .expect("error running IOSDashboard hybrid shell");
}
