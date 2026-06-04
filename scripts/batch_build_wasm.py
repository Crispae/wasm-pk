#!/usr/bin/env python3
"""Batch-test SBML → Rust → WASM compilation for all models in a directory."""

from __future__ import annotations

import argparse
import contextlib
import io
import os
import re
import subprocess
import sys
import tempfile
import traceback
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Optional

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from sbml_rust_generator import SbmlToRustConverter
from sbml_rust_generator.sbmlParser.parser import ParseSBMLFile


@dataclass
class WasmBuildResult:
    file: str
    status: str
    stage: str = "ok"
    species: Optional[int] = None
    reactions: Optional[int] = None
    rate_rules: Optional[int] = None
    n_state: Optional[int] = None
    nonzero_rhs: Optional[int] = None
    nonzero_jac: Optional[int] = None
    wasm_bytes: Optional[int] = None
    error: Optional[str] = None
    details: List[str] = field(default_factory=list)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Compile all SBML files to WASM and report successes and failures."
    )
    parser.add_argument(
        "--input",
        type=Path,
        default=PROJECT_ROOT / "SBMLs",
        help="Directory containing .sbml files (default: SBMLs/)",
    )
    parser.add_argument(
        "--build-script",
        type=Path,
        default=PROJECT_ROOT / "build_wasm.sh",
        help="Path to build_wasm.sh",
    )
    parser.add_argument(
        "--report",
        type=Path,
        default=PROJECT_ROOT / "SBMLs" / "wasm_build_report.txt",
        help="Write a detailed text report to this path",
    )
    parser.add_argument(
        "--keep-failures",
        type=Path,
        default=None,
        help="Optional directory to save generated .rs files for failed builds",
    )
    parser.add_argument(
        "--verbose",
        action="store_true",
        help="Print full tracebacks for failures",
    )
    return parser.parse_args()


def extract_rust_errors(output: str) -> List[str]:
    """Pull the most useful compiler errors from wasm-pack/cargo output."""
    lines = output.splitlines()
    errors: List[str] = []
    for i, line in enumerate(lines):
        if line.startswith("error:") or line.startswith("error[E"):
            chunk = lines[i : min(i + 6, len(lines))]
            errors.append("\n".join(chunk))
    if not errors and output.strip():
        tail = output.strip()[-2000:]
        errors.append(tail)
    return errors


def build_wasm(
    sbml_path: Path,
    build_script: Path,
    keep_failures_dir: Optional[Path],
    verbose: bool,
) -> WasmBuildResult:
    model_name = sbml_path.stem

    try:
        model_data = ParseSBMLFile(str(sbml_path))
    except Exception as exc:
        if verbose:
            traceback.print_exc()
        return WasmBuildResult(
            file=sbml_path.name,
            status="FAIL",
            stage="parse",
            error=str(exc),
        )

    try:
        converter = SbmlToRustConverter(model_data)
        info = converter.get_model_info()
        with contextlib.redirect_stdout(io.StringIO()):
            rust_code = converter.convert(model_name, wasm=True)
        ode_stats = converter.get_ode_stats()
    except Exception as exc:
        if verbose:
            traceback.print_exc()
        return WasmBuildResult(
            file=sbml_path.name,
            status="FAIL",
            stage="convert",
            error=str(exc),
        )

    # Numeric regression guard: a model that parses and even compiles but has
    # an all-zero ODE (e.g. rate rules silently dropped) integrates to a flat
    # line. Catch that here instead of shipping a dead model.
    if ode_stats["nonzero_rhs"] == 0 or ode_stats["nonzero_jac"] == 0:
        if keep_failures_dir is not None:
            keep_failures_dir.mkdir(parents=True, exist_ok=True)
            (keep_failures_dir / f"{model_name}.rs").write_text(rust_code, encoding="utf-8")
        return WasmBuildResult(
            file=sbml_path.name,
            status="FAIL",
            stage="no_dynamics",
            species=info["num_species"],
            reactions=info["num_reactions"],
            rate_rules=info.get("num_rate_rules"),
            n_state=ode_stats["n_state"],
            nonzero_rhs=ode_stats["nonzero_rhs"],
            nonzero_jac=ode_stats["nonzero_jac"],
            error=(
                f"Degenerate ODE: nonzero_rhs={ode_stats['nonzero_rhs']}, "
                f"nonzero_jac={ode_stats['nonzero_jac']} "
                f"(state={ode_stats['n_state']})"
            ),
        )

    if re.search(r"let\s+\w+\s*=\s*;", rust_code):
        bad_lines = [
            line.strip()
            for line in rust_code.splitlines()
            if re.search(r"let\s+\w+\s*=\s*;", line)
        ]
        if keep_failures_dir is not None:
            keep_failures_dir.mkdir(parents=True, exist_ok=True)
            (keep_failures_dir / f"{model_name}.rs").write_text(rust_code, encoding="utf-8")
        return WasmBuildResult(
            file=sbml_path.name,
            status="FAIL",
            stage="codegen",
            species=info["num_species"],
            reactions=info["num_reactions"],
            rate_rules=info.get("num_rate_rules"),
            n_state=ode_stats["n_state"],
            nonzero_rhs=ode_stats["nonzero_rhs"],
            nonzero_jac=ode_stats["nonzero_jac"],
            error="Generated invalid Rust (empty assignment)",
            details=bad_lines[:5],
        )

    with tempfile.TemporaryDirectory(prefix="batch_wasm_") as temp_dir:
        rust_file = Path(temp_dir) / f"{model_name}.rs"
        rust_file.write_text(rust_code, encoding="utf-8")
        out_dir = Path(temp_dir) / "pkg"

        env = os.environ.copy()
        env["WASM_OUT_NAME"] = model_name
        proc = subprocess.run(
            [str(build_script), str(rust_file), str(out_dir)],
            capture_output=True,
            text=True,
            env=env,
        )

        if proc.returncode != 0:
            combined = (proc.stdout or "") + "\n" + (proc.stderr or "")
            details = extract_rust_errors(combined)
            if keep_failures_dir is not None:
                keep_failures_dir.mkdir(parents=True, exist_ok=True)
                (keep_failures_dir / f"{model_name}.rs").write_text(rust_code, encoding="utf-8")
                log_path = keep_failures_dir / f"{model_name}.build.log"
                log_path.write_text(combined, encoding="utf-8")
            return WasmBuildResult(
                file=sbml_path.name,
                status="FAIL",
                stage="wasm_build",
                species=info["num_species"],
                reactions=info["num_reactions"],
                rate_rules=info.get("num_rate_rules"),
                n_state=ode_stats["n_state"],
                nonzero_rhs=ode_stats["nonzero_rhs"],
                nonzero_jac=ode_stats["nonzero_jac"],
                error=details[0].splitlines()[0] if details else "wasm-pack build failed",
                details=details,
            )

        wasm_file = out_dir / f"{model_name}_bg.wasm"
        wasm_bytes = wasm_file.stat().st_size if wasm_file.exists() else None

    return WasmBuildResult(
        file=sbml_path.name,
        status="OK",
        stage="ok",
        species=info["num_species"],
        reactions=info["num_reactions"],
        rate_rules=info.get("num_rate_rules"),
        n_state=ode_stats["n_state"],
        nonzero_rhs=ode_stats["nonzero_rhs"],
        nonzero_jac=ode_stats["nonzero_jac"],
        wasm_bytes=wasm_bytes,
    )


def print_summary(results: List[WasmBuildResult]) -> None:
    ok = sum(1 for r in results if r.status == "OK")
    total = len(results)

    print(f"\n=== SBML → WASM Build Results: {ok}/{total} succeeded ===\n")
    print(f"{'File':<35} {'Status':<6} {'Stage':<12} {'Species':<8} {'Reactions':<10} {'WASM bytes'}")
    print("-" * 95)

    for result in results:
        if result.status == "OK":
            print(
                f"{result.file:<35} {result.status:<6} {result.stage:<12} "
                f"{result.species:<8} {result.reactions:<10} {result.wasm_bytes}"
            )
        else:
            print(
                f"{result.file:<35} {result.status:<6} {result.stage:<12} "
                f"{result.species or '-':<8} {result.reactions or '-':<10} -"
            )

    failures = [r for r in results if r.status == "FAIL"]
    if failures:
        print(f"\n--- Failures ({len(failures)}) ---")
        for result in failures:
            print(f"\n{result.file} [{result.stage}]")
            print(f"  {result.error}")
            for detail in result.details[:3]:
                for line in detail.splitlines()[:4]:
                    print(f"    {line}")


def write_report(report_path: Path, results: List[WasmBuildResult]) -> None:
    lines: List[str] = []
    ok = sum(1 for r in results if r.status == "OK")
    lines.append(f"SBML → WASM build report: {ok}/{len(results)} succeeded")
    lines.append("")

    for result in results:
        lines.append(f"{'=' * 80}")
        lines.append(f"File: {result.file}")
        lines.append(f"Status: {result.status}")
        lines.append(f"Stage: {result.stage}")
        if result.species is not None:
            lines.append(f"Species: {result.species}, Reactions: {result.reactions}")
        if result.rate_rules is not None:
            lines.append(
                f"Rate rules: {result.rate_rules}, State vars: {result.n_state}, "
                f"Non-zero RHS: {result.nonzero_rhs}, Non-zero Jacobian: {result.nonzero_jac}"
            )
        if result.wasm_bytes is not None:
            lines.append(f"WASM size: {result.wasm_bytes} bytes")
        if result.error:
            lines.append(f"Error: {result.error}")
        for detail in result.details:
            lines.append("")
            lines.append(detail)
        lines.append("")

    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text("\n".join(lines), encoding="utf-8")


def main() -> int:
    args = parse_args()

    if not args.input.is_dir():
        print(f"Error: input directory not found: {args.input}", file=sys.stderr)
        return 1
    if not args.build_script.is_file():
        print(f"Error: build script not found: {args.build_script}", file=sys.stderr)
        return 1

    sbml_files = sorted(
        p for p in args.input.iterdir()
        if p.is_file() and p.suffix.lower() in (".sbml", ".xml")
    )
    if not sbml_files:
        print(f"Error: no .sbml/.xml files found in {args.input}", file=sys.stderr)
        return 1

    results = [
        build_wasm(path, args.build_script, args.keep_failures, args.verbose)
        for path in sbml_files
    ]

    print_summary(results)
    write_report(args.report, results)
    print(f"\nDetailed report written to: {args.report}")

    if args.keep_failures is not None:
        failed = sum(1 for r in results if r.status == "FAIL")
        if failed:
            print(f"Saved {failed} failed model artifacts to: {args.keep_failures}")

    return 0 if all(r.status == "OK" for r in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
