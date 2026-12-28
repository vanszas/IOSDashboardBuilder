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

fn find_app_root() -> Option<PathBuf> {
    if let Ok(exe) = std::env::current_exe() {
        let mut cur = exe.parent().map(|p| p.to_path_buf());
        for _ in 0..6 {
            if let Some(dir) = cur {
                if dir.join("app.py").is_file() {
                    return Some(dir);
                }
                cur = dir.parent().map(|p| p.to_path_buf());
            } else {
                break;
            }
        }
    }
    if let Ok(cwd) = std::env::current_dir() {
        if cwd.join("app.py").is_file() {
            return Some(cwd);
        }
    }
    let fallback = PathBuf::from(r"D:\Debugger");
    if fallback.join("app.py").is_file() {
        return Some(fallback);
    }
    None
}

fn spawn_python_sidecar() -> Option<Child> {
    if backend_ready() {
        return None;
    }
    let root = find_app_root()?;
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

fn send_shutdown_signal() {
    let addr: SocketAddr = "127.0.0.1:8765".parse().unwrap();
    if let Ok(mut stream) = TcpStream::connect_timeout(&addr, Duration::from_millis(200)) {
        use std::io::Write;
        let _ = stream.write_all(b"POST /app/shutdown HTTP/1.1\r\nHost: 127.0.0.1:8765\r\nContent-Length: 0\r\nConnection: close\r\n\r\n");
    }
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
                        send_shutdown_signal();
                        let _ = c.kill();
                    }
                };
            }
        })
        .run(tauri::generate_context!())
        .expect("error running IOSDashboard hybrid shell");
}
