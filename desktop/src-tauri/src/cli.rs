mod layout;

fn main() {
    let root = layout::root();
    match layout::python(&root)
        .args(std::env::args_os().skip(1))
        .status()
    {
        Ok(status) => std::process::exit(status.code().unwrap_or(5)),
        Err(_) => {
            eprintln!(
                r#"{{"error":{{"code":"RUNTIME_MISSING","message":"找不到程序随附的 Python 运行库。"}}}}"#
            );
            std::process::exit(5);
        }
    }
}
