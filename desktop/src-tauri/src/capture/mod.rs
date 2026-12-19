//! Native device access is initiated only by the visible capture dialog.
mod audio;
mod camera;
mod screen;
mod window;
pub(crate) use window::foreground_id;

use crate::{
    engine::{err, Engine, Reply},
    CLOSING,
};
use serde_json::{json, Value};
use std::{
    sync::{
        atomic::{AtomicBool, Ordering},
        Arc,
    },
    thread,
    time::Duration,
};
use tauri::{
    AppHandle, Emitter, Manager, PhysicalPosition, PhysicalSize, State, WebviewUrl, WebviewWindow,
    WebviewWindowBuilder,
};
use windows::core::HSTRING;
use windows::Win32::{
    Foundation::CloseHandle,
    System::{
        Memory::*,
        Performance::{QueryPerformanceCounter, QueryPerformanceFrequency},
    },
};

type CapResult<T = ()> = Result<T, Box<dyn std::error::Error + Send + Sync>>;

fn clock_us() -> u64 {
    let mut freq = 0;
    let mut ticks = 0;
    unsafe {
        if QueryPerformanceFrequency(&mut freq).is_err()
            || QueryPerformanceCounter(&mut ticks).is_err()
            || freq <= 0
        {
            return 0;
        }
    }
    (ticks as u128 * 1_000_000 / freq as u128) as u64
}

struct Mapping(MEMORY_MAPPED_VIEW_ADDRESS, usize);
// A view belongs to exactly one capture producer. No slice outlives send().
unsafe impl Send for Mapping {}
impl Drop for Mapping {
    fn drop(&mut self) {
        unsafe {
            let _ = UnmapViewOfFile(self.0);
        }
    }
}

#[derive(Clone)]
struct Stream {
    engine: Engine,
    id: String,
    data: Value,
    epoch: u64,
    stopped: Arc<AtomicBool>,
}
impl Stream {
    fn running(&self) -> bool {
        !self.stopped.load(Ordering::Acquire) && !CLOSING.load(Ordering::Acquire)
    }
    fn report(&self, code: &str) {
        if self.running() {
            let _ = self
                .engine
                .request("capture_error", &json!({"id":self.id,"code":code}));
        }
        self.stopped.store(true, Ordering::Release);
    }
    fn channel(&self, video: bool) -> CapResult<Channel> {
        let name = self.data["name"]
            .as_str()
            .filter(|s| s.starts_with("Local\\EmotionScope."))
            .ok_or("name")?;
        let stride = self.data["stride"].as_u64().ok_or("stride")? as usize;
        let audio = self.data["audio_bytes"].as_u64().ok_or("audio")? as usize;
        if stride > 4096 * 2160 * 4 || (video && stride == 0) || audio != 65536 {
            return Err("invalid mapping size".into());
        }
        let size = (stride + audio) * 2;
        let view = unsafe {
            let h = OpenFileMappingW(FILE_MAP_WRITE.0, false, &HSTRING::from(name))?;
            let v = MapViewOfFile(h, FILE_MAP_WRITE, 0, 0, size);
            let _ = CloseHandle(h);
            v
        };
        if view.Value.is_null() {
            return Err("map".into());
        }
        Ok(Channel {
            memory: Mapping(view, size),
            stream: self.clone(),
            seq: 0,
            video,
            start: if video { 0 } else { stride * 2 },
            stride: if video { stride } else { audio },
        })
    }
}

struct Channel {
    memory: Mapping,
    stream: Stream,
    seq: u64,
    video: bool,
    start: usize,
    stride: usize,
}
impl Channel {
    fn write(&mut self, len: usize) -> CapResult<&mut [u8]> {
        let start = self.start + (self.seq as usize % 2) * self.stride;
        if len > self.stride || start + len > self.memory.1 {
            return Err("slot length".into());
        }
        // ACK is synchronous. The peer copies data before returning the slot.
        unsafe {
            Ok(std::slice::from_raw_parts_mut(
                self.memory.0.Value.cast::<u8>().add(start),
                len,
            ))
        }
    }
    fn send(&mut self, stamp: u64, mut msg: Value) -> CapResult {
        if !self.stream.running() {
            return Ok(());
        }
        msg["id"] = json!(self.stream.id);
        msg["epoch"] = json!(self.stream.epoch);
        msg["seq"] = json!(self.seq);
        msg["slot"] = json!(self.seq % 2);
        msg["track"] = json!(if self.video { "visual" } else { "audio" });
        msg["qpc_us"] = json!(stamp);
        self.seq += 1;
        let v = self
            .stream
            .engine
            .request("feed", &msg)
            .map_err(|_| "feed")?;
        if v["active"] != true || v["ready"] != true || v["epoch"] != self.stream.epoch {
            self.stream.stopped.store(true, Ordering::Release)
        }
        Ok(())
    }
    fn video(&mut self, stamp: u64, w: u32, h: u32) -> CapResult {
        self.send(stamp, json!({"format":"bgra8","w":w,"h":h}))
    }
}

struct Com;
impl Com {
    fn init() -> CapResult<Self> {
        unsafe {
            windows::Win32::System::WinRT::RoInitialize(
                windows::Win32::System::WinRT::RO_INIT_MULTITHREADED,
            )?;
        }
        Ok(Self)
    }
}
impl Drop for Com {
    fn drop(&mut self) {
        unsafe {
            windows::Win32::System::WinRT::RoUninitialize();
        }
    }
}

fn enumerate() -> Vec<Value> {
    let mut out = screen::displays();
    let Ok(_com) = Com::init() else { return out };
    let _ = camera::list(&mut out);
    let _ = audio::list(&mut out);
    out
}

#[tauri::command]
pub async fn capture_devices(engine: State<'_, Engine>) -> Reply {
    let engine = engine.inner().clone();
    tauri::async_runtime::spawn_blocking(move || {
        let all = enumerate();
        engine.request("devices", &json!({"devices":all}))?;
        Ok(Value::Array(all))
    })
    .await
    .map_err(|_| err("DEVICES", "无法列出本机设备。"))?
}

#[tauri::command]
pub async fn capture_windows() -> Reply {
    tauri::async_runtime::spawn_blocking(|| Value::Array(window::list()))
        .await
        .map_err(|_| err("WINDOW", "无法列出窗口。"))
}

#[tauri::command]
pub async fn window_preview(id: String) -> Reply<tauri::ipc::Response> {
    tauri::async_runtime::spawn_blocking(move || {
        window::preview(&id).map(tauri::ipc::Response::new)
    })
    .await
    .map_err(|_| err("WINDOW", "读取窗口失败。"))?
}

#[tauri::command]
pub async fn pick_region(app: AppHandle, display_id: String) -> Reply {
    let d = screen::find(&display_id)?;
    if app.get_webview_window("selector").is_some() {
        return Ok(Value::Null); // Ignore repeated key presses during selection.
    }
    let selector = WebviewWindowBuilder::new(
        &app,
        "selector",
        WebviewUrl::App("index.html#selector".into()),
    )
    .title("EmotionScope 框选区域")
    .decorations(false)
    .transparent(true)
    .visible(false)
    .skip_taskbar(true)
    .always_on_top(true)
    .resizable(false)
    .build()
    .map_err(|_| err("OVERLAY", "无法打开选区窗口。"))?;
    let bad = |_| err("DISPLAY_CHANGED", "显示设备已变化，请重新选择。");
    let place = PhysicalPosition::new(d.x, d.y);
    #[cfg(feature = "qa-ui")]
    let place = if std::env::var_os("EMOTIONSCOPE_QA_PORT").is_some() {
        PhysicalPosition::new(-10000, -8500)
    } else {
        place
    };
    // Hide the studio only for selection. Restore even on Alt+F4 or a failed
    // overlay setup, otherwise the user can be stranded with no visible window.
    let restore = app.clone();
    selector.on_window_event(move |event| {
        if matches!(event, tauri::WindowEvent::Destroyed) && !CLOSING.load(Ordering::Relaxed) {
            crate::show(&restore);
        }
    });
    let placed = selector
        .set_position(place)
        .and_then(|()| selector.set_size(PhysicalSize::new(d.w, d.h)))
        .and_then(|()| {
            if let Some(main) = app.get_webview_window("main") {
                main.hide()?;
            }
            selector.show()
        })
        .and_then(|()| selector.set_focus());
    if let Err(e) = placed {
        let _ = selector.destroy();
        return Err(bad(e));
    }
    Ok(Value::Null)
}

#[tauri::command]
pub async fn finish_region(app: AppHandle, window: WebviewWindow, rect: Option<Value>) -> Reply {
    if window.label() != "selector" {
        return Err(err("WINDOW", "选区窗口已关闭。"));
    }
    if let Some(r) = rect {
        let _ = app.emit_to("main", "roi-picked", r);
    }
    let _ = window.destroy();
    Ok(Value::Null)
}

fn guard(stream: Stream, src: Value, video: bool) -> thread::JoinHandle<()> {
    thread::spawn(move || {
        let code = match src["kind"].as_str() {
            Some("roi") if screen::anchored(&src) => "WINDOW",
            Some("roi") => "ROI",
            Some("camera") => "CAMERA",
            Some("mic") => "MIC",
            Some("process") => "PROCESS",
            _ => "LOOPBACK",
        };
        let Ok(_com) = Com::init() else {
            stream.report(code);
            return;
        };
        let Ok(channel) = stream.channel(video) else {
            stream.report("MAPPING");
            return;
        };
        let result = match code {
            "ROI" | "WINDOW" => screen::start(channel, &src),
            "CAMERA" => camera::start(channel, &src),
            _ => audio::start(channel, &src),
        };
        if result.is_err() && stream.running() {
            stream.report(code)
        }
    })
}

fn manage(engine: Engine, app: AppHandle, source: Value, id: String, data: Value) {
    let kind = source["kind"].as_str().unwrap_or_default();
    let video = matches!(kind, "roi" | "camera");
    let audio = if video { &source["audio"] } else { &source };
    let mut threads = Vec::new();
    let mut active: Option<Stream> = None;
    let protected =
        kind == "roi" && !screen::anchored(&source) && source.get("_test_own_window").is_none();
    if protected {
        let ok = app
            .get_webview_window("main")
            .is_some_and(|w| w.set_content_protected(true).is_ok());
        if !ok {
            let _ = engine.request("capture_error", &json!({"id":id,"code":"ROI"}));
            return;
        }
    }
    let mut failures = 0u8;
    while !CLOSING.load(Ordering::Acquire) {
        // This is a read-only readiness probe. Never replay a buffer submission.
        let state = match engine.request("feed", &json!({"id":id})) {
            Ok(value) => {
                failures = 0;
                value
            }
            Err(_) if failures < 4 => {
                failures += 1;
                thread::sleep(Duration::from_millis(100));
                continue;
            }
            Err(_) => {
                let _ = engine.request("capture_error", &json!({"id":id,"code":"CONNECTION"}));
                break;
            }
        };
        if state["active"] != true {
            break;
        }
        let epoch = state["epoch"].as_u64().unwrap_or_default();
        if active
            .as_ref()
            .is_some_and(|s| state["ready"] != true || epoch != s.epoch || !s.running())
        {
            active
                .take()
                .unwrap()
                .stopped
                .store(true, Ordering::Release);
            for handle in threads.drain(..) {
                let handle: thread::JoinHandle<()> = handle;
                let _ = handle.join();
            }
        }
        if active.is_none() && state["ready"] == true {
            let stream = Stream {
                engine: engine.clone(),
                id: id.clone(),
                data: data.clone(),
                epoch,
                stopped: Arc::new(false.into()),
            };
            if video {
                threads.push(guard(stream.clone(), source.clone(), true))
            }
            if !audio.is_null() {
                threads.push(guard(stream.clone(), audio.clone(), false))
            }
            active = Some(stream)
        }
        if threads.iter().any(|t| t.is_finished()) && active.as_ref().is_some_and(Stream::running) {
            active.as_ref().unwrap().report("DISCONNECTED");
            break;
        }
        thread::sleep(Duration::from_millis(80))
    }
    if let Some(s) = active {
        s.stopped.store(true, Ordering::Release);
    }
    for t in threads {
        let _ = t.join();
    }
    if protected {
        if let Some(w) = app.get_webview_window("main") {
            let _ = w.set_content_protected(false);
        }
    }
}

#[tauri::command]
pub async fn capture_start(
    app: AppHandle,
    engine: State<'_, Engine>,
    request: Value,
    window_size: Option<[u32; 2]>,
) -> Reply {
    let engine = engine.inner().clone();
    tauri::async_runtime::spawn_blocking(move || {
        let mut request = request;
        let mut source = request["source"].clone();
        if source["kind"] == "roi" {
            if screen::anchored(&source) {
                source["_window_size"] = json!(window_size);
                request["source"]["display_id"] = json!("window");
            }
            #[cfg(feature = "qa-ui")]
            let fixture = source["display_id"] == "__self__"
                && std::env::var_os("EMOTIONSCOPE_QA_PORT").is_some();
            #[cfg(not(feature = "qa-ui"))]
            let fixture = false;
            if !fixture {
                screen::validate(&source)?;
            }
        }
        #[cfg(feature = "qa-ui")]
        let source = if source["display_id"] == "__self__" {
            let mut source = source;
            let handle = app
                .get_webview_window("main")
                .and_then(|w| w.hwnd().ok())
                .ok_or_else(|| err("QA", "没有测试窗口"))?;
            source["_test_own_window"] = json!(handle.0 as usize);
            source
        } else {
            source
        };
        let mut reply = engine.request("start_capture", &json!({"request":request}))?;
        let session = reply["session"].take();
        let id = session["id"]
            .as_str()
            .ok_or_else(|| err("SESSION", "创建会话失败。"))?
            .to_owned();
        let data = reply["buffer"].take();
        thread::spawn(move || manage(engine, app, source, id, data));
        Ok(session)
    })
    .await
    .map_err(|_| err("CAPTURE", "无法开始采集。"))?
}
