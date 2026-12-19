use super::*;
use windows::{
    Devices::Enumeration::{DeviceClass, DeviceInformation},
    Graphics::Imaging::BitmapSize,
    Media::{
        Capture::{
            Frames::{
                MediaFrameReaderAcquisitionMode, MediaFrameReaderStartStatus, MediaFrameSourceKind,
            },
            MediaCapture, MediaCaptureInitializationSettings, MediaCaptureMemoryPreference,
            MediaCaptureSharingMode, StreamingCaptureMode,
        },
        MediaProperties::MediaEncodingSubtypes,
    },
    Storage::Streams::{Buffer, DataReader},
};

pub(super) fn list(out: &mut Vec<Value>) -> CapResult {
    let devices = DeviceInformation::FindAllAsyncDeviceClass(DeviceClass::VideoCapture)?.join()?;
    for d in devices {
        if let (Ok(id), Ok(name)) = (d.Id(), d.Name()) {
            out.push(json!({"kind":"camera","device_id":id.to_string_lossy(),"name":name.to_string_lossy()}))
        }
    }
    Ok(())
}

pub(super) fn start(mut ch: Channel, source: &Value) -> CapResult {
    let settings = MediaCaptureInitializationSettings::new()?;
    settings.SetVideoDeviceId(&HSTRING::from(
        source["device_id"].as_str().ok_or("camera")?,
    ))?;
    settings.SetStreamingCaptureMode(StreamingCaptureMode::Video)?;
    settings.SetSharingMode(MediaCaptureSharingMode::SharedReadOnly)?;
    settings.SetMemoryPreference(MediaCaptureMemoryPreference::Cpu)?;
    let camera = MediaCapture::new()?;
    camera.InitializeWithSettingsAsync(&settings)?.join()?;
    let src = camera
        .FrameSources()?
        .into_iter()
        .filter_map(|entry| entry.Value().ok())
        .find(|src| {
            src.Info()
                .and_then(|v| v.SourceKind())
                .is_ok_and(|k| k == MediaFrameSourceKind::Color)
        })
        .ok_or("color source")?;
    let format = src.CurrentFormat()?.VideoFormat()?;
    let (w, h) = (format.Width()?, format.Height()?);
    if w == 0 || h == 0 {
        return Err("resolution".into());
    }
    let ratio =
        f64::min(1., 1920. / w.max(h) as f64).min((1920. * 1080. / (w as f64 * h as f64)).sqrt());
    let w = (w as f64 * ratio) as u32 & !1;
    let h = (h as f64 * ratio) as u32 & !1;
    let reader = camera
        .CreateFrameReaderWithSubtypeAndSizeAsync(
            &src,
            &MediaEncodingSubtypes::Bgra8()?,
            BitmapSize {
                Width: w,
                Height: h,
            },
        )?
        .join()?;
    reader.SetAcquisitionMode(MediaFrameReaderAcquisitionMode::Realtime)?;
    if reader.StartAsync()?.join()? != MediaFrameReaderStartStatus::Success {
        return Err("camera start".into());
    }
    let buffer = Buffer::Create(w * h * 4)?;
    let mut last = std::time::Instant::now();
    while ch.stream.running() {
        if let Ok(frame) = reader.TryAcquireLatestFrame() {
            let now = clock_us();
            let stamp = frame
                .SystemRelativeTime()
                .and_then(|t| t.Value())
                .map(|t| t.Duration as u64 / 10)
                .ok()
                .filter(|t| t.abs_diff(now) < 2_000_000)
                .unwrap_or(now);
            let bmp = frame.VideoMediaFrame()?.SoftwareBitmap()?;
            bmp.CopyToBuffer(&buffer)?;
            let bytes = DataReader::FromBuffer(&buffer)?;
            bytes.ReadBytes(ch.write((w * h * 4) as usize)?)?;
            bmp.Close()?;
            frame.Close()?;
            ch.video(stamp, w, h)?;
            last = std::time::Instant::now();
        } else if last.elapsed() > Duration::from_secs(5) {
            return Err("camera disconnected".into());
        }
        thread::sleep(Duration::from_millis(5));
    }
    reader.StopAsync()?.join()?;
    reader.Close()?;
    camera.Close()?;
    Ok(())
}
