fn main() {
    println!("cargo:rerun-if-changed=assets/3dxtrad.ico");
    println!("cargo:rerun-if-changed=assets/3dxtrad.rc");
    println!("cargo:rerun-if-env-changed=THREEDXTRAD_VERSION");
    let version = std::env::var("THREEDXTRAD_VERSION")
        .unwrap_or_else(|_| env!("CARGO_PKG_VERSION").to_owned());
    let parts: Vec<_> = version.split('.').collect();
    assert!(
        parts.len() == 3 && parts.iter().all(|part| part.parse::<u16>().is_ok()),
        "invalid 3dxtrad version {version}"
    );
    println!("cargo:rustc-env=THREEDXTRAD_VERSION={version}");
    let out = std::path::PathBuf::from(std::env::var_os("OUT_DIR").expect("Cargo OUT_DIR"));
    std::fs::write(
        out.join("3dxtrad-version.h"),
        format!(
            "#define APP_VERSION {},0\n#define APP_VERSION_TEXT \"{version}\"\n",
            parts.join(",")
        ),
    )
    .expect("write the Windows version header");
    embed_resource::compile("assets/3dxtrad.rc", embed_resource::NONE)
        .manifest_required()
        .expect("compile the 3dxtrad icon and Windows version information");
}
