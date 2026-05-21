#!/bin/bash
set -euo pipefail

if [ "$#" -ne 2 ]; then
    echo "Usage: build_wasm.sh <input_rust_file> <output_dir>"
    exit 1
fi

INPUT_FILE=$(realpath "$1")
OUTPUT_DIR=$(realpath -m "$2")
WASM_OUT_NAME=${WASM_OUT_NAME:-sbml_model}

if [ ! -f "$INPUT_FILE" ]; then
    echo "Input Rust file does not exist: $INPUT_FILE" >&2
    exit 1
fi

if ! command -v cargo >/dev/null 2>&1; then
    echo "cargo is required but was not found in PATH" >&2
    exit 1
fi

if ! command -v wasm-pack >/dev/null 2>&1; then
    echo "wasm-pack is required but was not found in PATH" >&2
    exit 1
fi

PROJECT_NAME="sbml_wasm_project"
TEMP_DIR=$(mktemp -d "${TMPDIR:-/tmp}/sbml_wasm_build.XXXXXX")
TEMP_OUTPUT=$(mktemp -d "${TMPDIR:-/tmp}/sbml_wasm_output.XXXXXX")
trap 'rm -rf "$TEMP_DIR" "$TEMP_OUTPUT"' EXIT

cd "$TEMP_DIR"

cargo new --lib "$PROJECT_NAME" >/dev/null
cd "$PROJECT_NAME"

# Configure Cargo.toml - replace the entire file
cat > Cargo.toml <<EOF
[package]
name = "sbml_wasm_project"
version = "0.1.0"
edition = "2021"

[lib]
crate-type = ["cdylib"]

[dependencies]
wasm-bindgen = "0.2"
serde = { version = "1.0", features = ["derive"] }
serde_json = "1.0"
diffsol = "0.6.3"
getrandom = { version = "0.2", features = ["js"] }
EOF

# Copy the input file to src/lib.rs
cp "$INPUT_FILE" src/lib.rs

# Build with wasm-pack to a temporary output directory
echo "Building WASM package..."
wasm-pack build --target web --out-dir "$TEMP_OUTPUT" --out-name "$WASM_OUT_NAME"

# Copy the output to the final destination
echo "Copying output to $OUTPUT_DIR..."
rm -rf "$OUTPUT_DIR"
mkdir -p "$OUTPUT_DIR"
cp -r "$TEMP_OUTPUT"/* "$OUTPUT_DIR"/

echo "Build complete! Output in $OUTPUT_DIR"
