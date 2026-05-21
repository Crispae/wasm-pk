#!/usr/bin/env python3
"""Build a static SBML simulation site from an SBML file.

The CLI compiles an SBML model to WebAssembly via the Rust generator in this
repository, drops the resulting WASM artifacts into the React/Vite boilerplate
app (alongside ``package.json``), runs ``npm ci && npm run build`` to produce
a static Vite ``dist/`` bundle, and copies that bundle to the requested output
directory ready for GitHub Pages deployment.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Iterable, List, Optional


PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from sbml_rust_generator import SbmlToRustConverter
from sbml_rust_generator.sbmlParser.parser import ParseSBMLFile


WASM_ARTIFACTS = (
    "{name}.js",
    "{name}.d.ts",
    "{name}_bg.wasm",
    "{name}_bg.wasm.d.ts",
)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Compile an SBML model to WASM and bundle it into the React/Vite "
            "boilerplate UI to produce a static site for GitHub Pages."
        )
    )
    parser.add_argument(
        "--input",
        required=True,
        type=Path,
        help="Path to the SBML file to compile.",
    )
    parser.add_argument(
        "--output",
        required=True,
        type=Path,
        help="Directory where the built static site (Vite dist) will be written.",
    )
    parser.add_argument(
        "--web-dir",
        type=Path,
        default=None,
        help=(
            "Directory containing the React/Vite app (must contain package.json). "
            "Defaults to the current working directory."
        ),
    )
    parser.add_argument(
        "--model-name",
        default="sbml_model",
        help=(
            "Base name used for the generated Rust module and wasm-pack output "
            "(should match the JS import name used by the UI, default sbml_model)."
        ),
    )
    parser.add_argument(
        "--build-script",
        type=Path,
        default=PROJECT_ROOT / "build_wasm.sh",
        help="Path to the Rust-to-WASM build script.",
    )
    parser.add_argument(
        "--vite-base",
        default=None,
        help=(
            "Base path passed to the Vite build via the VITE_BASE env var (e.g. "
            "/repo-name/ for GitHub Pages project sites). vite.config.ts is "
            "expected to honour this env var."
        ),
    )
    parser.add_argument(
        "--npm",
        default="npm",
        help="Path to the npm executable (default: npm on PATH).",
    )
    parser.add_argument(
        "--skip-npm-install",
        action="store_true",
        help="Skip `npm ci`. Useful for local dev where node_modules is cached.",
    )
    parser.add_argument(
        "--keep-rust",
        action="store_true",
        help="Copy the generated Rust source into the output dir for debugging.",
    )
    parser.add_argument(
        "--keep-wasm-in-web-dir",
        action="store_true",
        help=(
            "Leave the generated WASM artifacts in the web app dir after the "
            "build. Default removes them to keep the repo clean."
        ),
    )
    return parser.parse_args()


def resolve_web_dir(web_dir: Optional[Path]) -> Path:
    candidate = (web_dir or Path.cwd()).resolve()
    return candidate


def validate_inputs(input_file: Path, web_dir: Path, build_script: Path) -> None:
    if not input_file.is_file():
        raise FileNotFoundError(f"SBML input file does not exist: {input_file}")

    if not web_dir.is_dir():
        raise FileNotFoundError(f"Web app directory does not exist: {web_dir}")

    if not (web_dir / "package.json").is_file():
        raise FileNotFoundError(
            f"Web app directory must contain package.json: {web_dir}"
        )

    if not (web_dir / "index.html").is_file():
        raise FileNotFoundError(f"Web app directory must contain index.html: {web_dir}")

    if not build_script.is_file():
        raise FileNotFoundError(f"WASM build script does not exist: {build_script}")


def reset_output_dir(output_dir: Path) -> None:
    if output_dir.exists():
        if not output_dir.is_dir():
            raise NotADirectoryError(
                f"Output path exists but is not a directory: {output_dir}"
            )
        shutil.rmtree(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)


def wasm_artifact_names(model_name: str) -> List[str]:
    return [pattern.format(name=model_name) for pattern in WASM_ARTIFACTS]


def remove_existing_artifacts(web_dir: Path, model_name: str) -> None:
    for name in wasm_artifact_names(model_name):
        target = web_dir / name
        if target.exists():
            target.unlink()


def copy_wasm_into_web_dir(pkg_dir: Path, web_dir: Path, model_name: str) -> List[Path]:
    copied: List[Path] = []
    for name in wasm_artifact_names(model_name):
        src = pkg_dir / name
        if not src.exists():
            raise FileNotFoundError(
                f"Expected wasm-pack artifact not found: {src}"
            )
        dst = web_dir / name
        shutil.copy2(src, dst)
        copied.append(dst)
    return copied


def write_site_config(web_dir: Path, model_name: str, model_info: dict) -> Path:
    config = {
        "model_name": model_name,
        "wasm_package": {
            "js": f"{model_name}.js",
            "wasm": f"{model_name}_bg.wasm",
        },
        "model_info": model_info,
    }
    config_path = web_dir / "sbml-wasm-config.json"
    config_path.write_text(
        json.dumps(config, indent=2) + "\n",
        encoding="utf-8",
    )
    return config_path


def run_subprocess(cmd: Iterable[str], cwd: Path, env: Optional[dict] = None) -> None:
    cmd_list = list(cmd)
    pretty = " ".join(cmd_list)
    print(f"$ {pretty}  (cwd={cwd})")
    subprocess.run(cmd_list, check=True, cwd=str(cwd), env=env)


def run_vite_build(
    web_dir: Path,
    npm: str,
    vite_base: Optional[str],
    skip_install: bool,
) -> None:
    env = os.environ.copy()
    if vite_base:
        env["VITE_BASE"] = vite_base

    if not skip_install:
        run_subprocess([npm, "ci"], web_dir, env=env)
    run_subprocess([npm, "run", "build"], web_dir, env=env)


def copy_dist_to_output(web_dir: Path, output_dir: Path) -> None:
    dist_dir = web_dir / "dist"
    if not dist_dir.is_dir():
        raise FileNotFoundError(
            f"Vite did not produce a dist/ directory at {dist_dir}"
        )
    if dist_dir.resolve() == output_dir.resolve():
        return
    for item in dist_dir.iterdir():
        target = output_dir / item.name
        if item.is_dir():
            shutil.copytree(item, target)
        else:
            shutil.copy2(item, target)


def build_site(args: argparse.Namespace) -> None:
    input_file = args.input.resolve()
    output_dir = args.output.resolve()
    web_dir = resolve_web_dir(args.web_dir)
    build_script = args.build_script.resolve()

    validate_inputs(input_file, web_dir, build_script)

    print(f"Parsing SBML: {input_file}")
    model_data = ParseSBMLFile(str(input_file))
    converter = SbmlToRustConverter(model_data)

    print("Generating WASM-compatible Rust...")
    rust_code = converter.convert(args.model_name, wasm=True)

    reset_output_dir(output_dir)
    remove_existing_artifacts(web_dir, args.model_name)

    copied_artifacts: List[Path] = []
    try:
        with tempfile.TemporaryDirectory(prefix="sbml2wasm_") as temp_dir:
            rust_file = Path(temp_dir) / f"{args.model_name}.rs"
            rust_file.write_text(rust_code, encoding="utf-8")

            if args.keep_rust:
                shutil.copy2(rust_file, output_dir / f"{args.model_name}.rs")

            pkg_dir = Path(temp_dir) / "pkg"
            env = os.environ.copy()
            env["WASM_OUT_NAME"] = args.model_name
            print("Building WASM package via wasm-pack...")
            subprocess.run(
                [str(build_script), str(rust_file), str(pkg_dir)],
                check=True,
                env=env,
            )

            copied_artifacts = copy_wasm_into_web_dir(pkg_dir, web_dir, args.model_name)

        config_path = write_site_config(
            web_dir, args.model_name, converter.get_model_info()
        )
        copied_artifacts.append(config_path)

        run_vite_build(
            web_dir,
            npm=args.npm,
            vite_base=args.vite_base,
            skip_install=args.skip_npm_install,
        )

        copy_dist_to_output(web_dir, output_dir)
    finally:
        if not args.keep_wasm_in_web_dir:
            for path in copied_artifacts:
                try:
                    if path.exists():
                        path.unlink()
                except OSError:
                    pass

    print(f"Static site written to: {output_dir}")


def main() -> int:
    try:
        build_site(parse_args())
    except subprocess.CalledProcessError as exc:
        print(f"error: command failed with exit code {exc.returncode}", file=sys.stderr)
        return exc.returncode
    except Exception as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
