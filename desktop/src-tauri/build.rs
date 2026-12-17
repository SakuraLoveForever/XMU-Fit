fn main() {
    #[cfg(target_os = "macos")]
    {
        println!("cargo:rerun-if-changed=src/snapshot.m");
        cc::Build::new()
            .file("src/snapshot.m")
            .flag("-fobjc-arc")
            .flag("-fblocks")
            .compile("fitness_snapshot");
    }
    tauri_build::build()
}
