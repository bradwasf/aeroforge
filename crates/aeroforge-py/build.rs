fn main() {
    // On macOS an extension module must leave libpython symbols unresolved at link time.
    pyo3_build_config::add_extension_module_link_args();
}
