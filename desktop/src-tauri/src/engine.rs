use crate::layout;
use parking_lot::Mutex;
use serde::Deserialize;
use serde_json::{json, Value};
use std::{
    fs,
    io::{Read, Write},
    os::windows::{fs::OpenOptionsExt, io::AsRawHandle, process::CommandExt},
    path::PathBuf,
    process::{Child, Stdio},
    sync::{
        atomic::{AtomicBool, Ordering},
        Arc,
    },
    thread,
    time::{Duration, Instant},
};
use windows::Win32::{Foundation::HANDLE, System::Pipes::GetNamedPipeServerProcessId};

pub type Reply<T = Value> = Result<T, Value>;
const MAX: usize = 32 * 1024 * 1024;
pub fn err(code: &str, msg: &str) -> Value {
    json!({"code":code,"message":msg})
}
fn offline() -> Value {
    err(
        "ENGINE_OFFLINE",
        "引擎连接已断开。可重新连接并从历史记录恢复。",
    )
}

#[derive(Clone, Deserialize)]
struct Endpoint {
    v: u32,
    pipe: String,
    pid: u32,
    token: String,
}

impl Endpoint {
    fn call(&self, method: &str, args: &Value) -> Reply<Vec<u8>> {
        let request =
            serde_json::to_vec(&json!({"v":1,"token":self.token,"method":method,"params":args}))
                .map_err(|_| offline())?;
        if self.v != 1 || !self.pipe.starts_with(r"\\.\pipe\EmotionScope.") || request.len() > MAX {
            return Err(err("INVALID_ENDPOINT", "管道版本或长度错误。"));
        }
        // First-time CUDA initialization can hold the engine's interpreter lock.
        // Retry only the connection, before any request byte has been sent.
        let start = Instant::now();
        let mut pipe = loop {
            match fs::OpenOptions::new()
                .read(true)
                .write(true)
                .security_qos_flags(0x00100000)
                .open(&self.pipe)
            {
                Ok(p) => break p,
                Err(e)
                    if e.raw_os_error() == Some(231)
                        && start.elapsed() < Duration::from_secs(5) =>
                {
                    thread::sleep(Duration::from_millis(10));
                }
                Err(e)
                    if matches!(e.raw_os_error(), Some(2 | 233))
                        && start.elapsed() < Duration::from_millis(450) =>
                {
                    thread::sleep(Duration::from_millis(12));
                }
                Err(_) => return Err(offline()),
            }
        };
        let mut pid = 0;
        unsafe { GetNamedPipeServerProcessId(HANDLE(pipe.as_raw_handle()), &mut pid) }
            .map_err(|_| offline())?;
        if pid != self.pid {
            return Err(err("IDENTITY", "管道所属进程已变化。"));
        }
        pipe.write_all(&(request.len() as u32).to_le_bytes())
            .map_err(|_| offline())?;
        pipe.write_all(&request).map_err(|_| offline())?;
        let mut size = [0; 4];
        pipe.read_exact(&mut size).map_err(|_| offline())?;
        let n = u32::from_le_bytes(size) as usize;
        if n > MAX || n == 0 {
            return Err(offline());
        }
        let mut bytes = vec![0; n];
        pipe.read_exact(&mut bytes).map_err(|_| offline())?;
        Ok(bytes)
    }
    fn json(&self, method: &str, args: &Value) -> Reply {
        unpack(&self.call(method, args)?)
    }
}

fn unpack(buf: &[u8]) -> Reply {
    let mut data: Value = serde_json::from_slice(buf).map_err(|_| offline())?;
    if data["ok"] == true {
        Ok(data["result"].take())
    } else {
        Err(data["error"].take())
    }
}

#[derive(Clone)]
pub struct Engine(Arc<Inner>);
struct Inner {
    root: PathBuf,
    active: Mutex<Option<Endpoint>>,
    child: Mutex<Option<Child>>,
    exiting: AtomicBool,
}
impl Engine {
    pub fn new(root: PathBuf) -> Self {
        Self(Arc::new(Inner {
            root,
            active: Mutex::new(None),
            child: Mutex::new(None),
            exiting: AtomicBool::new(false),
        }))
    }

    fn endpoint(&self) -> Reply<Endpoint> {
        if self.0.exiting.load(Ordering::Relaxed) {
            return Err(offline());
        }
        let mut active = self.0.active.lock();
        if let Some(endpoint) = active.as_ref() {
            return Ok(endpoint.clone());
        }
        let info = self.0.root.join("data/control.json");
        let deadline = Instant::now() + Duration::from_secs(25);
        let mut launched = false;
        loop {
            if let Some(endpoint) = fs::read(&info)
                .ok()
                .and_then(|b| serde_json::from_slice::<Endpoint>(&b).ok())
            {
                if let Ok(v) = endpoint.json("hello", &json!({})) {
                    if v["pid"] == endpoint.pid && v["app"] == "EmotionScope" && v["v"] == 1 {
                        endpoint.json("attach", &json!({"pid":std::process::id()}))?;
                        *active = Some(endpoint.clone());
                        return Ok(endpoint);
                    }
                }
            }
            if !launched {
                let mut child = self.0.child.lock();
                if child
                    .as_mut()
                    .is_none_or(|c| c.try_wait().ok().flatten().is_some())
                {
                    *child = Some(
                        layout::python(&self.0.root)
                            .arg("serve")
                            .current_dir(&self.0.root)
                            .creation_flags(0x08000000)
                            .stdin(Stdio::null())
                            .stdout(Stdio::null())
                            .stderr(Stdio::null())
                            .spawn()
                            .map_err(|_| {
                                err("RUNTIME_MISSING", "缺少本地运行库，请完整解压程序目录。")
                            })?,
                    );
                }
                launched = true;
            }
            if Instant::now() > deadline || self.0.exiting.load(Ordering::Relaxed) {
                return Err(err(
                    "START_FAILED",
                    "分析引擎启动超时，请检查 data 目录写入权限和运行库。",
                ));
            }
            thread::sleep(Duration::from_millis(55));
        }
    }
    pub fn request(&self, method: &str, args: &Value) -> Reply {
        let endpoint = self.endpoint()?;
        let result = endpoint.json(method, args);
        if let Err(ref e) = result {
            if e["code"] == "ENGINE_OFFLINE" {
                let mut state = self.0.active.lock();
                if state.as_ref().is_some_and(|x| x.pid == endpoint.pid) {
                    *state = None
                }
            }
        }
        result
    }
    pub fn bytes(&self, method: &str, args: &Value) -> Reply<Vec<u8>> {
        let mut buf = self.endpoint()?.call(method, args)?;
        if buf.first() == Some(&b'@') {
            buf.remove(0);
            return Ok(buf);
        }
        Err(unpack(&buf).err().unwrap_or_else(offline))
    }
    pub fn shutdown(&self) {
        if self.0.exiting.swap(true, Ordering::SeqCst) {
            return;
        }
        if let Some(ep) = self.0.active.lock().take() {
            let _ = ep.json("exit", &json!({}));
        }
        if let Some(mut child) = self.0.child.lock().take() {
            let until = Instant::now() + Duration::from_secs(12);
            while Instant::now() < until {
                if child.try_wait().ok().flatten().is_some() {
                    return;
                }
                thread::sleep(Duration::from_millis(75))
            }
            // A Child handle still refers to our process, even if the numeric PID is reused.
            let _ = child.kill();
            let _ = child.wait();
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn jsonl_round_trip() {
        let input = include_str!("../../../tests/fixtures/session.jsonl");
        let mut latest = std::collections::HashMap::new();
        for (i, line) in input.lines().enumerate() {
            let v: Value = serde_json::from_str(line).unwrap();
            assert_eq!(v["seq"], i + 1);
            let message = json!({"ok":true,"result":v});
            let out = unpack(&serde_json::to_vec(&message).unwrap()).unwrap();
            assert_eq!(v, out);
            latest.insert(out["event_id"].as_str().unwrap().to_owned(), out);
        }
        assert_eq!(latest.len(), 5);
        assert_eq!(latest["e3"]["rev"], 2);
        assert_eq!(latest["e5"]["status"], "unavailable");
    }
    #[test]
    fn reject_bad_pipe_name() {
        let ep = Endpoint {
            v: 1,
            pipe: "untrusted".into(),
            pid: 0,
            token: "".into(),
        };
        assert_eq!(
            ep.json("hello", &json!({})).unwrap_err()["code"],
            "INVALID_ENDPOINT"
        );
    }
}
