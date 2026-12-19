//! Let WebView2 handle Explorer drops. Resolve a single DOM File on a separate
//! frame so Wry never parses file messages as Tauri commands.
use tauri::WebviewWindow;
use webview2_com::{
    take_pwstr, FrameCreatedEventHandler, FrameWebMessageReceivedEventHandler,
    Microsoft::Web::WebView2::Win32::{
        ICoreWebView2Controller4, ICoreWebView2File, ICoreWebView2Frame2,
        ICoreWebView2WebMessageReceivedEventArgs2, ICoreWebView2_4,
    },
};
use windows::core::{Interface, HSTRING, PWSTR};

fn path_from_drop(
    args: ICoreWebView2WebMessageReceivedEventArgs2,
) -> windows::core::Result<String> {
    unsafe {
        let objects = args.AdditionalObjects()?;
        let mut count = 0;
        objects.Count(&mut count)?;
        if count != 1 {
            return Ok(String::new());
        }
        let file = objects.GetValueAtIndex(0)?.cast::<ICoreWebView2File>()?;
        let mut path = PWSTR::null();
        file.Path(&mut path)?;
        Ok(take_pwstr(path))
    }
}

pub fn install(window: &WebviewWindow) -> tauri::Result<()> {
    window.with_webview(|view| unsafe {
        let messages = FrameWebMessageReceivedEventHandler::create(Box::new(|frame, args| {
            let (Some(frame), Some(args)) = (frame, args) else {
                return Ok(());
            };
            let mut url = PWSTR::null();
            args.Source(&mut url)?;
            let url = take_pwstr(url);
            if url != "http://tauri.localhost/drop.html"
                && !(cfg!(dev) && url == "http://127.0.0.1:1420/drop.html")
            {
                return Ok(());
            }
            let mut message = PWSTR::null();
            args.TryGetWebMessageAsString(&mut message)?;
            if take_pwstr(message) != "media-drop" {
                return Ok(());
            }
            let path = args.cast().and_then(path_from_drop).unwrap_or_default();
            frame
                .cast::<ICoreWebView2Frame2>()?
                .PostWebMessageAsString(&HSTRING::from(path))?;
            Ok(())
        }));
        let created = FrameCreatedEventHandler::create(Box::new(move |_, args| {
            if let Some(args) = args {
                let frame = args.Frame()?.cast::<ICoreWebView2Frame2>()?;
                frame.add_WebMessageReceived(&messages, &mut 0)?;
            }
            Ok(())
        }));
        // Tauri's dragDropEnabled is off so WebView2 owns the OS drop target.
        let controller = view.controller();
        let result = controller.CoreWebView2().and_then(|webview| {
            controller
                .cast::<ICoreWebView2Controller4>()?
                .SetAllowExternalDrop(true)?;
            webview
                .cast::<ICoreWebView2_4>()?
                .add_FrameCreated(&created, &mut 0)
        });
        if let Err(error) = result {
            eprintln!("WebView2 file drop unavailable: {error}");
        }
    })
}
