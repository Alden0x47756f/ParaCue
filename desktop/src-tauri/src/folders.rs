//! Directory metadata for the in-app local file picker. No file contents or writes.
use crate::engine::{err, Reply};
use serde::Serialize;
use std::{
    fs,
    os::windows::fs::MetadataExt,
    path::{Component, Path, PathBuf, Prefix},
    time::UNIX_EPOCH,
};
use tauri::{Manager, WebviewWindow};
use windows::{
    core::PCWSTR,
    Win32::Storage::FileSystem::{
        GetDriveTypeW, GetLogicalDrives, FILE_ATTRIBUTE_HIDDEN, FILE_ATTRIBUTE_SYSTEM,
    },
};

#[derive(Serialize)]
pub struct Listing {
    path: PathBuf,
    parent: Option<PathBuf>,
    places: Vec<(String, PathBuf)>,
    entries: Vec<Entry>,
    file: Option<String>,
}

#[derive(Serialize)]
struct Entry {
    name: String,
    folder: bool,
    bytes: u64,
    modified: u128,
}

fn local_drive(letter: u8) -> bool {
    let root = [letter as u16, b':' as u16, b'\\' as u16, 0];
    // Removable, fixed, optical, or RAM disk. Network shares are not media sources.
    matches!(
        unsafe { GetDriveTypeW(PCWSTR(root.as_ptr())) },
        2 | 3 | 5 | 6
    )
}

fn check_local(path: &Path) -> Reply<()> {
    let mut components = path.components();
    if let Some(Component::Prefix(p)) = components.next() {
        if let Prefix::Disk(letter) = p.kind() {
            if components.next() == Some(Component::RootDir)
                && !components.any(|c| c.as_os_str().to_string_lossy().contains(':'))
                && local_drive(letter)
            {
                return Ok(());
            }
        }
    }
    Err(err("LOCAL_FOLDER", "请选择本机上的文件夹。"))
}

fn browse(dir: &Path, places: Vec<(String, PathBuf)>, extensions: &[String]) -> Reply<Listing> {
    check_local(dir)?;
    let fail = |_| err("FOLDER", "无法打开这个位置，请检查路径和访问权限。");
    let resolved = dir.canonicalize().map_err(fail)?;
    // canonicalize on Windows returns a verbatim path. Recheck the resolved
    // target before listing it so that a junction cannot point to a share.
    let raw = resolved
        .to_str()
        .ok_or_else(|| err("FOLDER", "无法读取这个路径。"))?;
    let local = Path::new(raw.strip_prefix(r"\\?\").unwrap_or(raw));
    check_local(local)?;
    let file = if local.is_file() {
        local
            .file_name()
            .and_then(|s| s.to_str())
            .map(str::to_owned)
    } else {
        None
    };
    let path = if file.is_some() {
        local.parent().unwrap_or(local)
    } else {
        local
    };
    let mut entries = Vec::new();
    for item in fs::read_dir(path).map_err(fail)?.flatten() {
        let Ok(meta) = item.metadata() else { continue };
        if meta.file_attributes() & (FILE_ATTRIBUTE_HIDDEN.0 | FILE_ATTRIBUTE_SYSTEM.0) != 0 {
            continue;
        }
        let folder = meta.is_dir();
        if !folder
            && !item
                .path()
                .extension()
                .and_then(|e| e.to_str())
                .is_some_and(|ext| extensions.iter().any(|e| ext.eq_ignore_ascii_case(e)))
        {
            continue;
        }
        let Ok(name) = item.file_name().into_string() else {
            continue;
        };
        entries.push(Entry {
            name,
            folder,
            bytes: meta.len(),
            modified: meta
                .modified()
                .ok()
                .and_then(|t| t.duration_since(UNIX_EPOCH).ok())
                .map(|t| t.as_millis())
                .unwrap_or_default(),
        });
    }
    Ok(Listing {
        path: path.into(),
        parent: path.parent().map(Path::to_path_buf),
        places,
        entries,
        file,
    })
}

#[tauri::command]
pub async fn browse_folder(
    window: WebviewWindow,
    path: Option<PathBuf>,
    extensions: Vec<String>,
    saving: bool,
) -> Reply<Listing> {
    if window.label() != "main" {
        return Err(err("WINDOW", "请在工作台选择文件。"));
    }
    tauri::async_runtime::spawn_blocking(move || {
        let dirs = window.path();
        let mut places = Vec::new();
        for (label, dir) in [
            ("桌面", dirs.desktop_dir()),
            ("下载", dirs.download_dir()),
            ("视频", dirs.video_dir()),
            ("图片", dirs.picture_dir()),
            ("音乐", dirs.audio_dir()),
            ("文档", dirs.document_dir()),
            ("主目录", dirs.home_dir()),
        ] {
            if let Ok(dir) = dir {
                if check_local(&dir).is_ok() && dir.is_dir() {
                    places.push((label.to_string(), dir));
                }
            }
        }
        let mask = unsafe { GetLogicalDrives() };
        for letter in b'A'..=b'Z' {
            if mask & (1 << (letter - b'A')) != 0 && local_drive(letter) {
                let drive = format!("{}:", letter as char);
                places.push((drive.clone(), PathBuf::from(format!(r"{drive}\"))));
            }
        }
        let preferred = if saving { "文档" } else { "视频" };
        let start = path
            .or_else(|| {
                places
                    .iter()
                    .find(|(label, _)| label == preferred)
                    .or_else(|| places.first())
                    .map(|(_, p)| p.clone())
            })
            .unwrap_or_else(crate::layout::root);
        browse(&start, places, &extensions)
    })
    .await
    .map_err(|_| err("FOLDER", "读取位置失败，请重试。"))?
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn only_local_absolute_paths() {
        for bad in [
            r"\\host\share",
            r"\\?\D:\raw",
            r".\here",
            r"C:file",
            r"C:\file:stream",
        ] {
            assert!(check_local(Path::new(bad)).is_err());
        }
    }

    #[test]
    fn filtered_directory_and_pasted_file() {
        let root = std::env::temp_dir().join(uuid::Uuid::new_v4().to_string());
        let child = root.join("样片 1.MP4");
        fs::create_dir_all(root.join("视频")).unwrap();
        fs::write(&child, "data").unwrap();
        fs::write(root.join("ignore.md"), "notes").unwrap();
        let result = browse(&child, vec![], &["mp4".into()]).unwrap();
        assert_eq!(result.file.as_deref(), Some("样片 1.MP4"));
        assert_eq!(result.entries.len(), 2);
        assert_eq!(browse(&root, vec![], &[]).unwrap().entries.len(), 1);
        fs::remove_file(child).unwrap();
        fs::remove_file(root.join("ignore.md")).unwrap();
        fs::remove_dir(root.join("视频")).unwrap();
        fs::remove_dir(root).unwrap();
    }
}
