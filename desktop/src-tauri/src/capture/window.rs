//! Only the chosen window supplies pixels, both for selection and the live crop.
//! Keep titles, native handles and the preview out of the engine and its history.
use super::*;
use std::sync::mpsc;
use windows::Win32::{
    Foundation::HWND,
    UI::WindowsAndMessaging::{GetWindowThreadProcessId, IsIconic},
};
use windows_capture::{
    capture::{Context, GraphicsCaptureApiHandler},
    frame::Frame,
    graphics_capture_api::InternalCaptureControl,
    settings::{
        ColorFormat, CursorCaptureSettings, DirtyRegionSettings, DrawBorderSettings,
        MinimumUpdateIntervalSettings, SecondaryWindowSettings, Settings,
    },
    window::Window,
};

fn key(window: Window) -> Option<String> {
    let hwnd = HWND(window.as_raw_hwnd());
    let mut pid = 0;
    let tid = unsafe { GetWindowThreadProcessId(hwnd, Some(&mut pid)) };
    if tid == 0 || pid == 0 || pid == std::process::id() || !window.is_valid() {
        return None;
    }
    Some(format!("window:{:x}-{pid}-{tid}", hwnd.0 as usize))
}

pub(crate) fn foreground_id() -> Option<String> {
    Window::foreground().ok().and_then(key)
}

pub(super) fn available(w: Window, id: &str) -> bool {
    key(w).as_deref() == Some(id) && !unsafe { IsIconic(HWND(w.as_raw_hwnd())).as_bool() }
}

pub(super) fn list() -> Vec<Value> {
    Window::enumerate()
        .unwrap_or_default()
        .into_iter()
        .filter_map(|w| {
            let id = key(w)?;
            let name = w.title().ok()?;
            if name.trim().is_empty() || name == "Program Manager" {
                return None;
            }
            Some(json!({
                "id":id,"name":name,
                "minimized":unsafe { IsIconic(HWND(w.as_raw_hwnd())).as_bool() }
            }))
        })
        .collect()
}

pub(super) fn find(id: &str) -> Reply<Window> {
    let w = Window::enumerate()
        .unwrap_or_default()
        .into_iter()
        .find(|&w| key(w).as_deref() == Some(id))
        .ok_or_else(|| err("WINDOW", "目标窗口已关闭，请刷新并重新选择。"))?;
    if unsafe { IsIconic(HWND(w.as_raw_hwnd())).as_bool() } {
        return Err(err("WINDOW", "请先还原目标窗口，再框选画面。"));
    }
    Ok(w)
}

struct Preview(Option<mpsc::Sender<Vec<u8>>>);
impl GraphicsCaptureApiHandler for Preview {
    type Flags = mpsc::Sender<Vec<u8>>;
    type Error = Box<dyn std::error::Error + Send + Sync>;
    fn new(ctx: Context<Self::Flags>) -> CapResult<Self> {
        Ok(Self(Some(ctx.flags)))
    }
    fn on_frame_arrived(&mut self, f: &mut Frame, control: InternalCaptureControl) -> CapResult {
        let (w, h) = (f.width(), f.height());
        if w < 48 || h < 48 {
            return Ok(());
        }
        let Some(tx) = self.0.take() else {
            return Ok(());
        };
        let mut buffer = f.buffer()?;
        let pitch = buffer.row_pitch() as usize;
        let data = buffer.as_raw_buffer();
        let bytes = preview_rgba(data, pitch, w, h)?;
        let _ = tx.send(bytes);
        control.stop();
        Ok(())
    }
}

// Width and height of the source followed by preview dimensions and packed RGBA.
// Downsample before IPC, but always select and crop in original physical pixels.
fn preview_rgba(data: &[u8], pitch: usize, w: u32, h: u32) -> CapResult<Vec<u8>> {
    if w == 0 || h == 0 || pitch < w as usize * 4 || data.len() / pitch < h as usize {
        return Err("invalid window frame".into());
    }
    let scale = (1800.0 / w as f64).min(1280.0 / h as f64).min(1.0);
    let pw = ((w as f64 * scale).round() as u32).max(1);
    let ph = ((h as f64 * scale).round() as u32).max(1);
    let mut result = Vec::with_capacity(16 + (pw * ph * 4) as usize);
    for dim in [w, h, pw, ph] {
        result.extend_from_slice(&dim.to_le_bytes());
    }
    for y in 0..ph {
        let offset = (y * h / ph) as usize * pitch;
        for x in 0..pw {
            let i = offset + (x * w / pw) as usize * 4;
            result.extend_from_slice(&[data[i + 2], data[i + 1], data[i], 255]);
        }
    }
    Ok(result)
}

fn snapshot(window: Window) -> CapResult<Vec<u8>> {
    let (tx, rx) = mpsc::channel();
    let settings = Settings::new(
        window,
        CursorCaptureSettings::WithoutCursor,
        DrawBorderSettings::Default,
        SecondaryWindowSettings::Default,
        MinimumUpdateIntervalSettings::Default,
        DirtyRegionSettings::Default,
        ColorFormat::Bgra8,
        tx,
    );
    let capture = Preview::start_free_threaded(settings).map_err(|_| "window capture")?;
    let result = rx.recv_timeout(Duration::from_secs(3));
    let _ = capture.stop();
    Ok(result?)
}

pub(super) fn preview(id: &str) -> Reply<Vec<u8>> {
    let window = find(id)?;
    let frame = snapshot(window)
        .map_err(|_| err("WINDOW", "无法读取该窗口，请确认窗口可见且允许捕获。"))?;
    if !available(window, id) {
        return Err(err("WINDOW", "窗口已变化，请重新选择。"));
    }
    Ok(frame)
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    #[ignore = "run tools/test-window-capture.ps1 with an interactive Windows desktop"]
    fn anchored_window_fixture() {
        let pid = std::env::var("ES_FIXTURE_PID")
            .unwrap()
            .parse::<u32>()
            .unwrap();
        let windows = list();
        let id = windows
            .iter()
            .find(|w| w["name"] == format!("ES-Test-Target-{pid}"))
            .unwrap()["id"]
            .as_str()
            .unwrap();
        assert_eq!(find(id).unwrap().process_id().unwrap(), pid);
        let check = |color: &[u8]| {
            let bytes = preview(id).unwrap();
            let w = u32::from_le_bytes(bytes[8..12].try_into().unwrap()) as usize;
            let at = 16 + 4 * (w * 64 + 80);
            assert_eq!(&bytes[at..at + 4], color);
        };
        check(&[255, 0, 0, 255]);
        std::fs::write(std::env::var("ES_FIXTURE_MOVE").unwrap(), b"move").unwrap();
        thread::sleep(Duration::from_millis(500));
        check(&[0, 255, 0, 255]);
    }
    #[test]
    fn preview_skips_padding_and_converts_bgra() {
        let result =
            preview_rgba(&[3, 2, 1, 0, 9, 9, 9, 9, 6, 5, 4, 0, 9, 9, 9, 9], 8, 1, 2).unwrap();
        assert_eq!(&result[16..], &[1, 2, 3, 255, 4, 5, 6, 255]);
        assert!(preview_rgba(&[0; 8], 8, 1, 2).is_err());
    }
}
