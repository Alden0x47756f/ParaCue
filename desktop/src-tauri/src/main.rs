#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]
mod capture;
mod drop_file;
mod engine;
mod folders;
mod layout;

use engine::{err, Engine, Reply};
use serde_json::{json, Value};
use std::{
    sync::atomic::{AtomicBool, AtomicU64, Ordering},
    time::Duration,
};
use tauri::{
    ipc::{Channel, Response},
    menu::{Menu, MenuItem},
    tray::{MouseButton, MouseButtonState, TrayIconBuilder, TrayIconEvent},
    AppHandle, Emitter, Manager, State, WindowEvent,
};
use tauri_plugin_global_shortcut::{GlobalShortcutExt, ShortcutState};

static CLOSING: AtomicBool = AtomicBool::new(false);
static SUB: AtomicU64 = AtomicU64::new(0);

struct TrayItems([MenuItem<tauri::Wry>; 4]);

#[tauri::command]
fn tray_language(items: State<'_, TrayItems>, english: bool) -> Result<(), String> {
    let labels = if english {
        ["Open ParaCue", "Pause or resume", "End current analysis", "Quit"]
    } else {
        ["打开 ParaCue", "暂停或恢复", "结束当前分析", "退出"]
    };
    for (item, label) in items.0.iter().zip(labels) {
        item.set_text(label).map_err(|e| e.to_string())?;
    }
    Ok(())
}

fn show(app: &AppHandle) {
    if let Some(window) = app.get_webview_window("main") {
        let _ = window.set_focusable(true);
        let _ = window.set_skip_taskbar(false);
        let _ = window.unminimize();
        let _ = window.show();
        let _ = window.set_focus();
    }
}

fn permit_media(app: &AppHandle, result: &Value) {
    for key in ["path", "preview"] {
        if let Some(path) = result[key].as_str() {
            if std::path::Path::new(path).is_file() {
                let _ = app.asset_protocol_scope().allow_file(path);
            }
        }
    }
}

#[tauri::command]
async fn rpc(app: AppHandle, engine: State<'_, Engine>, method: String, params: Value) -> Reply {
    let engine = engine.inner().clone();
    match method.as_str() {
        "import" | "asset" | "relink" | "create" | "status" | "sessions" | "control" | "delete"
        | "marker" | "rename_speaker" | "events" | "snapshot" | "overview" | "settings"
        | "edit_turn" | "question_hint" | "configure" | "capabilities" | "export"
        | "export_progress" | "web" | "preview" | "cancel_asset" | "http_on" | "http_off"
        | "http_status" | "benchmark" | "benchmark_status" | "cancel_benchmark" | "cameras"
        | "cloud" | "repair_captions" | "playback" | "compare_segment" | "study_observe"
        | "response_process" => {}
        _ => return Err(err("METHOD", "该操作不可用。")),
    }
    tauri::async_runtime::spawn_blocking(move || {
        let result = engine.request(&method, &params)?;
        if matches!(method.as_str(), "import" | "asset" | "relink" | "preview") {
            permit_media(&app, &result);
        }
        Ok(result)
    })
    .await
    .map_err(|_| err("THREAD", "本机任务中断。"))?
}

#[tauri::command]
async fn source_frame(engine: State<'_, Engine>, params: Value) -> Reply<Response> {
    let engine = engine.inner().clone();
    tauri::async_runtime::spawn_blocking(move || {
        let method = if params.get("asset_id").is_some() {
            "frame"
        } else {
            "live_frame"
        };
        engine.bytes(method, &params).map(Response::new)
    })
    .await
    .map_err(|_| err("FRAME", "无法读取画面。"))?
}

#[tauri::command]
fn watch(
    engine: State<'_, Engine>,
    id: String,
    after: u64,
    topics: Vec<String>,
    events: Channel<Value>,
) {
    let engine = engine.inner().clone();
    let ticket = SUB.fetch_add(1, Ordering::Relaxed) + 1;
    std::thread::spawn(move || {
        let mut seq = after;
        while SUB.load(Ordering::Relaxed) == ticket && !CLOSING.load(Ordering::Relaxed) {
            match engine.request(
                "stream",
                &json!({"id":id,"query":{"topics":topics,"after_seq":seq,"limit":220}}),
            ) {
                Ok(mut result) => {
                    seq = result["meta"]["after_seq"].as_u64().unwrap_or(seq);
                    let more = result["meta"]["more"] == true;
                    if !result["data"].as_array().is_none_or(|v| v.is_empty())
                        && events.send(result.take()).is_err()
                    {
                        break;
                    }
                    if !more {
                        std::thread::sleep(Duration::from_millis(40));
                    }
                }
                Err(e) => {
                    let _ = events.send(json!({"error":e}));
                    break;
                }
            }
        }
    });
}

#[tauri::command]
fn unwatch() {
    SUB.fetch_add(1, Ordering::Relaxed);
}

#[tauri::command]
fn shortcuts(app: AppHandle, keys: std::collections::BTreeMap<String, String>) -> Vec<String> {
    let manager = app.global_shortcut();
    let _ = manager.unregister_all();
    let mut failed = vec![];
    for (name, key) in keys {
        if key.is_empty() {
            continue;
        }
        if manager
            .on_shortcut(key.as_str(), move |app, _, event| {
                if event.state == ShortcutState::Pressed {
                    if name == "region" {
                        // Pin the window before device enumeration or restoring the studio can change focus.
                        let _ = app.emit_to(
                            "main",
                            "shortcut",
                            json!({"name":"region","target":capture::foreground_id()}),
                        );
                    } else {
                        let _ = app.emit("shortcut", &name);
                    }
                }
            })
            .is_err()
        {
            failed.push(key);
        }
    }
    failed
}

struct WindowRestore {
    size: tauri::PhysicalSize<u32>,
    position: tauri::PhysicalPosition<i32>,
    maximized: bool,
}
static RESTORE: std::sync::Mutex<Option<WindowRestore>> = std::sync::Mutex::new(None);
static IMPORTED: AtomicBool = AtomicBool::new(false);

#[tauri::command]
fn startup_files() -> Vec<String> {
    if IMPORTED.swap(true, Ordering::AcqRel) {
        return Vec::new();
    }
    std::env::args_os()
        .skip(1)
        .map(std::path::PathBuf::from)
        .filter(|p| p.is_file())
        .filter_map(|p| p.into_os_string().into_string().ok())
        .collect()
}

fn restore_window(main: &tauri::WebviewWindow, original: &WindowRestore) {
    let _ = main.set_always_on_top(false);
    let _ = main.set_resizable(true);
    let _ = main.set_min_size(Some(tauri::LogicalSize::new(880., 640.)));
    let _ = main.set_size(original.size);
    let _ = main.set_position(original.position);
    if original.maximized {
        let _ = main.maximize();
    }
}

fn compact(main: &tauri::WebviewWindow, on: bool) -> Reply {
    let failure = |_| err("WINDOW", "窗口无法切换，请稍后重试。");
    let mut restore = RESTORE
        .lock()
        .map_err(|_| err("WINDOW", "窗口状态不可用。"))?;
    if !on {
        if let Some(original) = restore.take() {
            restore_window(main, &original);
        }
    } else if restore.is_none() {
        let maximized = main.is_maximized().map_err(failure)?;
        if maximized {
            main.unmaximize().map_err(failure)?;
        }
        let original = WindowRestore {
            size: main.inner_size().map_err(failure)?,
            position: main.outer_position().map_err(failure)?,
            maximized,
        };
        let small = tauri::LogicalSize::new(440., 132.);
        let changed = main
            .set_min_size(Some(small))
            .and_then(|()| main.set_size(small))
            .and_then(|()| main.set_resizable(false))
            .and_then(|()| main.set_always_on_top(true));
        if let Err(e) = changed {
            restore_window(main, &original);
            return Err(failure(e));
        }
        *restore = Some(original);
    }
    Ok(json!(on))
}

#[tauri::command]
async fn window_action(app: AppHandle, engine: State<'_, Engine>, action: String) -> Reply {
    let main = app
        .get_webview_window("main")
        .ok_or_else(|| err("WINDOW", "窗口已关闭。"))?;
    match action.as_str() {
        "show" => show(&app),
        "hide" => {
            let _ = main.set_focusable(false);
            let _ = main.set_skip_taskbar(true);
            let _ = main.hide();
        }
        "compact" => return compact(&main, true),
        "restore" => return compact(&main, false),
        "exit" => {
            CLOSING.store(true, Ordering::SeqCst);
            let _ = main.set_focusable(false);
            let _ = main.set_skip_taskbar(true);
            let _ = main.hide();
            let engine = engine.inner().clone();
            let _ = tauri::async_runtime::spawn_blocking(move || engine.shutdown()).await;
            app.exit(0);
        }
        _ => return Err(err("WINDOW", "未知的窗口操作。")),
    }
    Ok(json!(true))
}

fn main() {
    let background = std::env::args_os().skip(1).any(|arg| arg == "--headless");
    #[cfg(feature = "qa-ui")]
    let background = background || std::env::var_os("EMOTIONSCOPE_QA_PORT").is_some();
    let root = layout::root();
    if root.join("runtime/python").is_dir() {
        let runtime = root.join("runtime/webview2");
        if runtime.join("msedgewebview2.exe").is_file() {
            std::env::set_var("WEBVIEW2_BROWSER_EXECUTABLE_FOLDER", runtime);
        }
    }
    std::env::set_var("WEBVIEW2_USER_DATA_FOLDER", root.join("data/webview"));
    std::env::set_var("WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS",
        "--disable-background-networking --disable-component-update --disable-sync --disable-crash-reporter --disable-quic --no-proxy-server --host-resolver-rules=\"MAP * ~NOTFOUND, EXCLUDE localhost, EXCLUDE 127.0.0.1, EXCLUDE *.localhost\" --no-first-run --disable-features=msEdgeShoppingAssistant,msEdgeCollections,OptimizationHints,MediaRouter --autoplay-policy=no-user-gesture-required");
    #[cfg(feature = "qa-ui")]
    if let Ok(value) = std::env::var("EMOTIONSCOPE_QA_PORT") {
        if let Ok(port) = value.parse::<u16>() {
            if port > 1024 {
                std::env::set_var("WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS",format!("{} --mute-audio --disable-background-timer-throttling --disable-renderer-backgrounding --disable-backgrounding-occluded-windows --remote-debugging-address=127.0.0.1 --remote-debugging-port={}",std::env::var("WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS").unwrap_or_default(),port));
            }
        }
    }
    let context = tauri::generate_context!();
    // Keep disposable UI tests out of the user's single-instance channel.
    #[cfg(feature = "qa-ui")]
    let context = {
        let mut test = context;
        test.config_mut().identifier.push_str(".qa");
        test
    };
    let engine = Engine::new(root);
    let app = tauri::Builder::default()
        .plugin(tauri_plugin_single_instance::init(|app, args, _| {
            if !args.iter().skip(1).any(|arg| arg == "--headless") {
                show(app);
            }
            let files: Vec<_> = args
                .into_iter()
                .skip(1)
                .filter(|s| std::path::Path::new(s).is_file())
                .collect();
            if !files.is_empty() {
                let _ = app.emit_to("main", "open-files", files);
            }
        }))
        .plugin(tauri_plugin_global_shortcut::Builder::new().build())
        .manage(engine.clone())
        .invoke_handler(tauri::generate_handler![
            rpc,
            folders::browse_folder,
            source_frame,
            watch,
            unwatch,
            window_action,
            tray_language,
            shortcuts,
            startup_files,
            capture::capture_devices,
            capture::capture_windows,
            capture::window_preview,
            capture::pick_region,
            capture::finish_region,
            capture::capture_start
        ])
        .setup(move |app| {
            drop_file::install(&app.get_webview_window("main").expect("main window"))?;
            let restore = MenuItem::with_id(app, "open", "打开 ParaCue", true, None::<&str>)?;
            let pause = MenuItem::with_id(app, "pause", "暂停或恢复", true, None::<&str>)?;
            let stop = MenuItem::with_id(app, "finish", "结束当前分析", true, None::<&str>)?;
            let quit = MenuItem::with_id(app, "exit", "退出", true, None::<&str>)?;
            let menu = Menu::with_items(app, &[&restore, &pause, &stop, &quit])?;
            app.manage(TrayItems([restore, pause, stop, quit]));
            TrayIconBuilder::new()
                .tooltip("ParaCue")
                .icon(app.default_window_icon().unwrap().clone())
                .menu(&menu)
                .show_menu_on_left_click(false)
                .on_menu_event(|app, event| match event.id().as_ref() {
                    "open" => show(app),
                    "exit" => {
                        show(app);
                        let _ = app.emit("close-requested", true);
                    }
                    other => {
                        let _ = app.emit("shortcut", other);
                    }
                })
                .on_tray_icon_event(|tray, event| {
                    if let TrayIconEvent::Click {
                        button: MouseButton::Left,
                        button_state: MouseButtonState::Up,
                        ..
                    } = event
                    {
                        show(tray.app_handle());
                    }
                })
                .build(app)?;
            // Never map a headless window. Moving a visible HWND off-screen
            // still gives it a taskbar button, a thumbnail and keyboard focus.
            if !background {
                show(app.handle());
            }
            Ok(())
        })
        .on_window_event(|window, event| {
            if let WindowEvent::CloseRequested { api, .. } = event {
                if window.label() == "main" && !CLOSING.load(Ordering::Relaxed) {
                    api.prevent_close();
                    let _ = window.emit("close-requested", false);
                }
            }
        })
        .build(context)
        .expect("无法启动 ParaCue");
    app.run(move |_, event| {
        if let tauri::RunEvent::Exit = event {
            engine.shutdown();
        }
    });
}
