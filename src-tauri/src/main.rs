#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

use std::fs;
use std::io::{Read, Write};
use std::net::{TcpListener, TcpStream};
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::sync::Mutex;
use std::time::{Duration, Instant};

use tauri::{Manager, RunEvent, WebviewUrl, WebviewWindowBuilder};

#[cfg(windows)]
use std::os::windows::process::CommandExt;

struct SidecarState(Mutex<Option<Child>>);

fn pick_free_port() -> u16 {
    TcpListener::bind("127.0.0.1:0")
        .and_then(|l| l.local_addr().map(|a| a.port()))
        .unwrap_or(18421)
}

fn find_sidecar_binary() -> Option<PathBuf> {
    let exe = std::env::current_exe().ok()?;
    let dir = exe.parent()?;
    let names = if cfg!(windows) {
        vec!["pse-backend.exe", "pse-backend-x86_64-pc-windows-msvc.exe"]
    } else if cfg!(target_os = "macos") {
        vec![
            "pse-backend",
            "pse-backend-aarch64-apple-darwin",
            "pse-backend-x86_64-apple-darwin",
        ]
    } else {
        vec!["pse-backend", "pse-backend-x86_64-unknown-linux-gnu"]
    };
    for name in names {
        let candidate = dir.join(name);
        if candidate.is_file() {
            return Some(candidate);
        }
    }
    None
}

fn wait_for_health(port: u16, timeout: Duration) -> bool {
    let deadline = Instant::now() + timeout;
    let addr = format!("127.0.0.1:{port}");
    while Instant::now() < deadline {
        if let Ok(mut stream) = TcpStream::connect(&addr) {
            let _ = stream.set_read_timeout(Some(Duration::from_millis(500)));
            let req = format!(
                "GET /api/v1/health HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nConnection: close\r\n\r\n"
            );
            if stream.write_all(req.as_bytes()).is_ok() {
                let mut buf = [0u8; 512];
                if let Ok(n) = stream.read(&mut buf) {
                    let resp = String::from_utf8_lossy(&buf[..n]);
                    if resp.contains("200 OK") || resp.contains("200 ") {
                        return true;
                    }
                }
            }
        }
        std::thread::sleep(Duration::from_millis(200));
    }
    false
}

fn read_desktop_key(data_dir: &Path) -> Option<String> {
    let key_path = data_dir.join("desktop_admin.key");
    let raw = fs::read_to_string(key_path).ok()?;
    let trimmed = raw.trim();
    if trimmed.is_empty() {
        None
    } else {
        Some(trimmed.to_string())
    }
}

fn spawn_sidecar(port: u16, data_dir: &Path) -> Option<Child> {
    let bin = find_sidecar_binary()?;
    let _ = fs::create_dir_all(data_dir);
    let log_file = fs::OpenOptions::new()
        .create(true)
        .append(true)
        .open(data_dir.join("sidecar.log"))
        .ok();
    let stderr_cfg = log_file
        .map(Stdio::from)
        .unwrap_or_else(Stdio::null);
    let mut cmd = Command::new(bin);
    cmd.args([
        "--host",
        "127.0.0.1",
        "--port",
        &port.to_string(),
        "--data-dir",
        &data_dir.to_string_lossy(),
    ])
    .stdin(Stdio::null())
    .stdout(Stdio::null())
    .stderr(stderr_cfg);

    #[cfg(windows)]
    cmd.creation_flags(0x0800_0000); // CREATE_NO_WINDOW

    cmd.spawn().ok()
}

fn js_quote(value: &str) -> String {
    let escaped = value
        .replace('\\', "\\\\")
        .replace('"', "\\\"")
        .replace('\n', "")
        .replace('\r', "");
    format!("\"{escaped}\"")
}

fn main() {
    let app = tauri::Builder::default()
        .manage(SidecarState(Mutex::new(None)))
        .setup(|app| {
            let port = pick_free_port();
            let data_dir = app
                .path()
                .app_data_dir()
                .unwrap_or_else(|_| std::env::temp_dir().join("PrivateSearchEngine"));

            let child = spawn_sidecar(port, &data_dir);
            let sidecar_ready = if let Some(c) = child {
                if let Ok(mut guard) = app.state::<SidecarState>().0.lock() {
                    *guard = Some(c);
                }
                wait_for_health(port, Duration::from_secs(25))
            } else {
                false
            };

            let target_url = if sidecar_ready {
                format!("http://127.0.0.1:{port}")
                    .parse()
                    .map(WebviewUrl::External)
                    .unwrap_or_else(|_| WebviewUrl::App("index.html".into()))
            } else {
                WebviewUrl::App("index.html".into())
            };

            let mut builder = WebviewWindowBuilder::new(app, "main", target_url)
                .title("Private Search Engine")
                .inner_size(1200.0, 820.0)
                .min_inner_size(420.0, 560.0)
                .resizable(true);

            if sidecar_ready {
                if let Some(token) = read_desktop_key(&data_dir) {
                    let init_js = format!(
                        "try{{window.__PSE_DESKTOP_TOKEN__={};}}catch(e){{}}",
                        js_quote(&token)
                    );
                    builder = builder.initialization_script(&init_js);
                }
            }

            builder.build()?;
            Ok(())
        })
        .build(tauri::generate_context!())
        .expect("error while building Private Search Engine desktop app");

    app.run(|handle, event| {
        if matches!(event, RunEvent::ExitRequested { .. } | RunEvent::Exit) {
            if let Ok(mut guard) = handle.state::<SidecarState>().0.lock() {
                if let Some(mut child) = guard.take() {
                    let _ = child.kill();
                    let _ = child.wait();
                }
            }
        }
    });
}
