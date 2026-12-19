fn main() {
    // Windows embeds the ICO in the executable's resources separately from the UI.
    println!("cargo:rerun-if-changed=icons/icon.ico");
    println!("cargo:rerun-if-changed=icons/icon.png");
    tauri_build::build();
}
