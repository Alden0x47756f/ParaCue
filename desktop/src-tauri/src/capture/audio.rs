use super::*;
use wasapi::{AudioClient, DeviceEnumerator, Direction, SampleType, StreamMode, WaveFormat};
use windows::{
    core::PWSTR,
    Win32::{
        Foundation::{FILETIME, HANDLE},
        System::Threading::{
            GetExitCodeProcess, GetProcessTimes, OpenProcess, QueryFullProcessImageNameW,
            PROCESS_NAME_FORMAT, PROCESS_QUERY_LIMITED_INFORMATION,
        },
    },
};

struct Process(HANDLE);
impl Drop for Process {
    fn drop(&mut self) {
        unsafe {
            let _ = CloseHandle(self.0);
        }
    }
}
impl Process {
    fn identify(pid: u32) -> CapResult<(Self, String, String)> {
        if pid == 0 || pid == std::process::id() {
            return Err("process".into());
        }
        let handle = Self(unsafe { OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, false, pid)? });
        let mut buf = [0u16; 1024];
        let mut size = buf.len() as u32;
        let mut c = FILETIME::default();
        unsafe {
            GetProcessTimes(
                handle.0,
                &mut c,
                &mut FILETIME::default(),
                &mut FILETIME::default(),
                &mut FILETIME::default(),
            )?;
            QueryFullProcessImageNameW(
                handle.0,
                PROCESS_NAME_FORMAT(0),
                PWSTR(buf.as_mut_ptr()),
                &mut size,
            )?;
        }
        let id = format!("{pid}-{:08x}{:08x}", c.dwHighDateTime, c.dwLowDateTime);
        let name = String::from_utf16_lossy(&buf[..size as usize]);
        let exe = name.rsplit('\\').next().unwrap_or_default();
        Ok((handle, id, format!("{exe} (PID {pid})")))
    }
    fn alive(&self) -> bool {
        let mut exit = 0;
        unsafe { GetExitCodeProcess(self.0, &mut exit).is_ok() && exit == 259 }
    }
}

pub(super) fn list(out: &mut Vec<Value>) -> CapResult {
    let devices = DeviceEnumerator::new()?;
    let mut ids = std::collections::HashSet::new();
    for (direction, kind) in [(Direction::Capture, "mic"), (Direction::Render, "loopback")] {
        let Ok(items) = devices.get_device_collection(&direction) else {
            continue;
        };
        let default = devices
            .get_default_device(&direction)
            .and_then(|d| d.get_id())
            .unwrap_or_default();
        for i in 0..items.get_nbr_devices()? {
            let Ok(device) = items.get_device_at_index(i) else {
                continue;
            };
            let Ok(id) = device.get_id() else { continue };
            let Ok(name) = device.get_friendlyname() else {
                continue;
            };
            out.push(json!({"kind":kind,"device_id":id,"name":name,"preferred":default==id}));
            if kind != "loopback" {
                continue;
            }
            let Ok(sessions) = device
                .get_iaudiosessionmanager()
                .and_then(|m| m.get_audiosessionenumerator())
            else {
                continue;
            };
            for index in 0..sessions.get_count().unwrap_or_default() {
                let Ok(pid) = sessions.get_session(index).and_then(|s| s.get_process_id()) else {
                    continue;
                };
                if !ids.insert(pid) {
                    continue;
                }
                if let Ok((_, id, name)) = Process::identify(pid) {
                    out.push(json!({"kind":"process","device_id":id,"name":name}));
                }
            }
        }
    }
    out.sort_by_key(|v| v["preferred"] != true);
    Ok(())
}

pub(super) fn start(mut channel: Channel, source: &Value) -> CapResult {
    let id = source["device_id"].as_str().ok_or("id")?;
    let process;
    let mut client = if source["kind"] == "process" {
        let pid = id.split('-').next().ok_or("pid")?.parse()?;
        let (handle, current, _) = Process::identify(pid)?;
        if current != id || !handle.alive() {
            return Err("process changed".into());
        }
        process = Some(handle);
        AudioClient::new_application_loopback_client(pid, true)?
    } else {
        process = None;
        let target = DeviceEnumerator::new()?.get_device(id)?;
        if (target.get_direction() == Direction::Capture) != (source["kind"] == "mic") {
            return Err("wrong device kind".into());
        }
        target.get_iaudioclient()?
    };
    let fmt = WaveFormat::new(32, 32, &SampleType::Float, 48000, 2, None);
    let mode = StreamMode::EventsShared {
        autoconvert: true,
        buffer_duration_hns: 0,
    };
    client.initialize_client(&fmt, &Direction::Capture, &mode)?;
    let wake = client.set_get_eventhandle()?;
    let input = client.get_audiocaptureclient()?;
    client.start_stream()?;
    let mut seq = 0;
    let mut next = 0;
    while channel.stream.running() {
        if process.as_ref().is_some_and(|p| !p.alive()) {
            return Err("process exited".into());
        }
        if wake.wait_for_event(120).is_err() {
            continue;
        }
        while channel.stream.running() && input.get_next_packet_size()?.is_some_and(|n| n > 0) {
            let dst = channel.write(65536)?;
            let (n, info) = input.read_from_device(dst)?;
            if n == 0 {
                break;
            }
            if info.flags.silent {
                dst[..n as usize * 8].fill(0)
            }
            let duration = n as u64 * 1_000_000 / 48000;
            let now = clock_us();
            let mut stamp = info.timestamp / 10;
            if info.flags.timestamp_error || stamp.abs_diff(now) > 3_000_000 {
                stamp = if next > 0 && now.abs_diff(next) < 120_000 {
                    next
                } else {
                    now.saturating_sub(duration)
                };
            }
            let gap = seq > 0 && (info.flags.data_discontinuity || stamp.abs_diff(next) > 24000);
            channel.send(stamp, json!({"format":"f32le_48k_stereo","n":n,"gap":gap}))?;
            seq += 1;
            next = stamp + duration;
        }
    }
    client.stop_stream()?;
    Ok(())
}
