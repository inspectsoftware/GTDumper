#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

use std::net::TcpListener;
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use tao::dpi::LogicalSize;
use tao::event::{Event, WindowEvent};
use tao::event_loop::{ControlFlow, EventLoop};
use tao::window::{Icon, Theme, WindowBuilder};
use wry::WebViewBuilder;

#[cfg(target_os = "windows")]
use std::os::windows::process::CommandExt;

#[cfg(target_os = "windows")]
const CREATE_NO_WINDOW: u32 = 0x0800_0000;

fn locate_project_root() -> PathBuf {
    if let Ok(exe) = std::env::current_exe() {
        let mut cur: Option<&Path> = exe.parent();
        for _ in 0..5 {
            if let Some(dir) = cur {
                if dir.join("backend").join("gtdumper").exists() {
                    return dir.to_path_buf();
                }
                cur = dir.parent();
            }
        }
    }
    std::env::current_dir().unwrap_or_else(|_| PathBuf::from("."))
}

fn find_free_port(preferred: u16) -> u16 {
    for p in preferred..preferred + 30 {
        if TcpListener::bind(("127.0.0.1", p)).is_ok() {
            return p;
        }
    }
    preferred
}

fn spawn_backend(root: &Path, port: u16) -> Option<Child> {
    let backend_dir = root.join("backend");
    let mut cmd = Command::new("python");
    cmd.arg("-m")
        .arg("gtdumper")
        .arg("serve")
        .arg("--host")
        .arg("127.0.0.1")
        .arg("--port")
        .arg(port.to_string())
        .current_dir(root)
        .env("PYTHONPATH", &backend_dir)
        .stdin(Stdio::null())
        .stdout(Stdio::null())
        .stderr(Stdio::null());

    #[cfg(target_os = "windows")]
    cmd.creation_flags(CREATE_NO_WINDOW);

    cmd.spawn().ok()
}

fn generate_app_icon() -> Option<Icon> {
    let size: u32 = 32;
    let mut rgba = vec![0u8; (size * size * 4) as usize];
    for y in 0..size {
        for x in 0..size {
            let idx = ((y * size + x) * 4) as usize;
            let dist = ((x as f32 - 15.5).powi(2) + (y as f32 - 15.5).powi(2)).sqrt();
            let lit = (dist - 9.0).abs() < 1.3 || dist < 3.0;
            let shade = if lit { 240 } else { 11 };
            rgba[idx] = shade;
            rgba[idx + 1] = shade;
            rgba[idx + 2] = shade;
            rgba[idx + 3] = 255;
        }
    }
    Icon::from_rgba(rgba, size, size).ok()
}

fn splash_html(url: &str) -> String {
    format!(
        r#"<!doctype html>
<html>
<head>
<meta charset="utf-8" />
<style>
  * {{ box-sizing: border-box; margin: 0; padding: 0; }}
  body {{
    height: 100vh;
    padding: 12px 16px;
    background: #0b0b0b;
    color: #b9b9b9;
    font: 13px/1.55 'JetBrains Mono', Consolas, ui-monospace, monospace;
    user-select: none;
  }}
  .hi {{ color: #f0f0f0; }}
  .dim {{ color: #6f6f6f; }}
  #status::after {{ content: '\2588'; animation: blink 1s steps(1) infinite; }}
  @keyframes blink {{ 50% {{ opacity: 0; }} }}
  #err {{ background: #f0f0f0; color: #0b0b0b; display: inline-block; padding: 0 4px; }}
  #err:empty {{ display: none; }}
</style>
</head>
<body>
  <div class="hi">gtdumper</div>
  <div class="dim">starting backend on {url_text}</div>
  <div id="status">waiting for /api/overview </div>
  <div id="err"></div>
  <script>
    const target = {url_json};
    let tries = 0;
    async function waitReady() {{
      tries++;
      try {{
        const r = await fetch(target + '/api/overview', {{ cache: 'no-store' }});
        if (r.ok) {{
          window.location.replace(target);
          return;
        }}
      }} catch (e) {{}}
      if (tries > 120) {{
        document.getElementById('err').textContent =
          '! backend did not start. check python 3 + aiohttp are on PATH';
        return;
      }}
      setTimeout(waitReady, 150);
    }}
    waitReady();
  </script>
</body>
</html>"#,
        url_json = format!("\"{}\"", url),
        url_text = url
    )
}

fn main() -> wry::Result<()> {
    let root = locate_project_root();
    let port = find_free_port(8787);
    let url = format!("http://127.0.0.1:{}", port);

    let mut backend_child = spawn_backend(&root, port);

    let event_loop = EventLoop::new();
    let mut wb = WindowBuilder::new()
        .with_title("gtdumper")
        .with_inner_size(LogicalSize::new(1460.0, 920.0))
        .with_min_inner_size(LogicalSize::new(980.0, 640.0))
        .with_theme(Some(Theme::Dark));

    if let Some(icon) = generate_app_icon() {
        wb = wb.with_window_icon(Some(icon));
    }

    let window = wb.build(&event_loop).expect("Failed to create native window");

    let webview_data = root.join("data").join("webview2");
    let _ = std::fs::create_dir_all(&webview_data);
    let mut web_ctx = wry::WebContext::new(Some(webview_data));

    let _webview = WebViewBuilder::with_web_context(&mut web_ctx)
        .with_background_color((11, 11, 11, 255))
        .with_html(splash_html(&url))
        .with_devtools(cfg!(debug_assertions))
        .build(&window)?;

    event_loop.run(move |event, _, control_flow| {
        *control_flow = ControlFlow::Wait;
        if let Event::WindowEvent {
            event: WindowEvent::CloseRequested,
            ..
        } = event
        {
            if let Some(ref mut child) = backend_child {
                let _ = child.kill();
                let _ = child.wait();
            }
            *control_flow = ControlFlow::Exit;
        }
    });
}
