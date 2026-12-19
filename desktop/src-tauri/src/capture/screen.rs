use super::*;
use windows::Win32::{
    Graphics::Gdi::{GetMonitorInfoW, HMONITOR, MONITORINFO},
    UI::HiDpi::{GetDpiForMonitor, MDT_EFFECTIVE_DPI},
};
use windows_capture::{
    capture::{Context, GraphicsCaptureApiHandler},
    frame::Frame,
    graphics_capture_api::InternalCaptureControl,
    monitor::Monitor,
    settings::{
        ColorFormat, CursorCaptureSettings, DirtyRegionSettings, DrawBorderSettings,
        MinimumUpdateIntervalSettings, SecondaryWindowSettings, Settings,
    },
};

pub(super) struct Display {
    pub x: i32,
    pub y: i32,
    pub w: u32,
    pub h: u32,
    monitor: Monitor,
    id: String,
    name: String,
    scale: f64,
}
fn all() -> Vec<Display> {
    let mut results = Vec::new();
    for m in Monitor::enumerate().unwrap_or_default() {
        let mut info = MONITORINFO {
            cbSize: std::mem::size_of::<MONITORINFO>() as u32,
            ..Default::default()
        };
        let handle = HMONITOR(m.as_raw_hmonitor());
        let (mut dpi, mut y) = (96, 96);
        unsafe {
            if !GetMonitorInfoW(handle, &mut info).as_bool() {
                continue;
            }
            let _ = GetDpiForMonitor(handle, MDT_EFFECTIVE_DPI, &mut dpi, &mut y);
        }
        let r = info.rcMonitor;
        let Ok(id) = m.device_name() else { continue };
        let name = m.name().unwrap_or_else(|_| "显示器".into());
        let index = m.index().unwrap_or(results.len() + 1);
        results.push(Display {
            x: r.left,
            y: r.top,
            w: (r.right - r.left) as u32,
            h: (r.bottom - r.top) as u32,
            monitor: m,
            id,
            name: format!("{index} {name}"),
            scale: dpi as f64 / 96.0,
        });
    }
    results.sort_by_key(|d| d.x != 0 || d.y != 0);
    results
}
pub(super) fn find(id: &str) -> Reply<Display> {
    all()
        .into_iter()
        .find(|d| d.id == id)
        .ok_or_else(|| err("MONITOR", "显示器已断开，请刷新后重选。"))
}
pub(super) fn displays() -> Vec<Value> {
    all().into_iter().map(|d|json!({"kind":"display","name":d.name,"device_id":d.id,"w":d.w,"h":d.h,"x":d.x,"y":d.y,"scale":d.scale})).collect()
}

#[derive(serde::Deserialize, Clone, Copy)]
struct Rect {
    x: u32,
    y: u32,
    w: u32,
    h: u32,
}
impl Rect {
    fn fits(&self, w: u32, h: u32) -> bool {
        self.w >= 48
            && self.h >= 48
            && self.x <= w
            && self.y <= h
            && self.w <= w - self.x
            && self.h <= h - self.y
    }
}
pub(super) fn anchored(source: &Value) -> bool {
    source["display_id"]
        .as_str()
        .is_some_and(|id| id.starts_with("window:"))
}

fn window_target(source: &Value) -> Reply<(windows_capture::window::Window, (u32, u32))> {
    let target = window::find(source["display_id"].as_str().unwrap_or_default())?;
    let (w, h) = serde_json::from_value::<(u32, u32)>(source["_window_size"].clone())
        .map_err(|_| err("WINDOW", "请重新框选目标窗口。"))?;
    if !serde_json::from_value::<Rect>(source["rect_px"].clone()).is_ok_and(|r| r.fits(w, h)) {
        return Err(err("INVALID_ROI", "选区应在窗口内，宽高至少 48 像素。"));
    }
    Ok((target, (w, h)))
}
pub(super) fn validate(source: &Value) -> Reply<()> {
    if anchored(source) {
        window_target(source)?;
        return Ok(());
    }
    let display = find(source["display_id"].as_str().unwrap_or_default())?;
    let rect = serde_json::from_value::<Rect>(source["rect_px"].clone());
    if rect.is_ok_and(|r| r.fits(display.w, display.h)) {
        Ok(())
    } else {
        Err(err(
            "INVALID_ROI",
            "选区必须位于同一屏幕内，宽高至少 48 像素。",
        ))
    }
}

struct Grab {
    ch: Channel,
    rect: Rect,
    expected: (u32, u32),
    failure: &'static str,
    last: u64,
}
impl GraphicsCaptureApiHandler for Grab {
    type Flags = (Channel, Rect, (u32, u32), &'static str);
    type Error = Box<dyn std::error::Error + Send + Sync>;
    fn new(ctx: Context<Self::Flags>) -> CapResult<Self> {
        Ok(Self {
            ch: ctx.flags.0,
            rect: ctx.flags.1,
            expected: ctx.flags.2,
            failure: ctx.flags.3,
            last: 0,
        })
    }
    fn on_frame_arrived(&mut self, f: &mut Frame, control: InternalCaptureControl) -> CapResult {
        if !self.ch.stream.running() {
            control.stop();
            return Ok(());
        }
        let r = self.rect;
        if !r.fits(f.width(), f.height())
            || (self.expected.0 != 0 && (f.width(), f.height()) != self.expected)
        {
            self.ch.stream.report(self.failure);
            control.stop();
            return Ok(());
        }
        let stamp = f
            .timestamp()
            .map(|t| t.Duration.max(0) as u64 / 10)
            .unwrap_or_else(|_| clock_us());
        if stamp > 0 && stamp <= self.last {
            return Ok(());
        }
        self.last = stamp;
        let mut buffer = f.buffer_crop(r.x, r.y, r.x + r.w, r.y + r.h)?;
        let pitch = buffer.row_pitch() as usize;
        let width = r.w as usize * 4;
        let data = buffer.as_raw_buffer();
        let dst = self.ch.write(width * r.h as usize)?;
        if pitch < width || data.len() < (r.h as usize - 1) * pitch + width {
            return Err("invalid texture pitch".into());
        }
        for (src, row) in data.chunks(pitch).zip(dst.chunks_exact_mut(width)) {
            row.copy_from_slice(&src[..width])
        }
        self.ch
            .video(if stamp == 0 { clock_us() } else { stamp }, r.w, r.h)
    }
    fn on_closed(&mut self) -> CapResult {
        if self.ch.stream.running() {
            self.ch.stream.report(self.failure)
        }
        Ok(())
    }
}
pub(super) fn start(channel: Channel, source: &Value) -> CapResult {
    let r: Rect = serde_json::from_value(source["rect_px"].clone())?;
    let stream = channel.stream.clone();
    let mut watched: Option<windows_capture::window::Window> = None;
    macro_rules! run {
        ($m:expr,$size:expr) => {{
            let settings = Settings::new(
                $m,
                CursorCaptureSettings::WithoutCursor,
                DrawBorderSettings::Default,
                SecondaryWindowSettings::Default,
                MinimumUpdateIntervalSettings::Default,
                DirtyRegionSettings::Default,
                ColorFormat::Bgra8,
                (
                    channel,
                    r,
                    $size,
                    if anchored(source) { "WINDOW" } else { "ROI" },
                ),
            );
            let capture = Grab::start_free_threaded(settings).map_err(|_| "wgc")?;
            while stream.running() && !capture.is_finished() {
                // Minimized windows can stop producing frames without closing.
                if watched.is_some_and(|w| {
                    !window::available(w, source["display_id"].as_str().unwrap_or_default())
                }) {
                    stream.report("WINDOW");
                    break;
                }
                thread::sleep(Duration::from_millis(32))
            }
            let _ = capture.stop();
        }};
    }
    #[cfg(feature = "qa-ui")]
    if let Some(hwnd) = source.get("_test_own_window").and_then(Value::as_u64) {
        run!(
            windows_capture::window::Window::from_raw_hwnd(hwnd as *mut _),
            (0, 0)
        );
        return Ok(());
    }
    if anchored(source) {
        let (target, size) = window_target(source).map_err(|_| "window")?;
        watched = Some(target);
        run!(target, size);
        return Ok(());
    }
    let d = find(source["display_id"].as_str().unwrap_or_default()).map_err(|_| "display")?;
    if !r.fits(d.w, d.h) {
        return Err("bounds".into());
    }
    run!(d.monitor, (d.w, d.h));
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn bounds_are_relative_to_one_display() {
        assert!(Rect {
            x: 50,
            y: 52,
            w: 150,
            h: 48
        }
        .fits(200, 100));
        assert!(!Rect {
            x: 40,
            y: 52,
            w: 150,
            h: 49
        }
        .fits(200, 100));
        assert!(!Rect {
            x: u32::MAX,
            y: 52,
            w: 150,
            h: 48
        }
        .fits(200, 100));
    }
}
