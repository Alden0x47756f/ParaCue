use std::path::{Path, PathBuf};
use std::process::Command;

pub fn root() -> PathBuf {
    let exe = std::env::current_exe().expect("executable path");
    let dir = exe.parent().expect("executable directory");
    if dir.join("engine/run.py").is_file() || dir.join("runtime/python").is_dir() {
        return dir.to_owned();
    }
    // Dev build run from desktop/src-tauri/target/{debug,release}.
    if let Some(path) = dir
        .ancestors()
        .find(|a| a.join("engine/pyproject.toml").is_file() && a.join("desktop/src-tauri").is_dir())
    {
        return path.to_owned();
    }
    dir.to_owned()
}

pub fn python(root: &Path) -> Command {
    let portable = root.join("runtime/python/python.exe");
    let exe = if root.join("runtime").is_dir() {
        portable
    } else {
        root.join("engine/.venv/Scripts/python.exe")
    };
    let mut cmd = Command::new(exe);
    cmd.arg("-I")
        .arg("-B")
        .arg(root.join("engine/run.py"))
        .env_remove("PYTHONHOME")
        .env_remove("PYTHONPATH")
        .env_remove("EMOTIONSCOPE_DATA")
        .env_remove("EMOTIONSCOPE_SETTINGS")
        .env("PYTHONUTF8", "1")
        .env("PYTHONDONTWRITEBYTECODE", "1");
    cmd
}
