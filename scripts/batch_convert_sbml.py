#!/usr/bin/env python3
"""Batch-test SBML to Rust conversion for all models in a directory."""

from __future__ import annotations

import argparse
import contextlib
import io
import sys
import traceback
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from sbml_rust_generator import SbmlToRustConverter
from sbml_rust_generator.sbmlParser.parser import ParseSBMLFile


@dataclass
class ConversionResult:
    file: str
    status: str
    species: Optional[int] = None
    reactions: Optional[int] = None
    rust_chars: Optional[int] = None
    output_path: Optional[str] = None
    error: Optional[str] = None


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Convert all SBML files in a directory to Rust and report results."
    )
    parser.add_argument(
        "--input",
        type=Path,
        default=PROJECT_ROOT / "SBMLs",
        help="Directory containing .sbml files (default: SBMLs/)",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=None,
        help="Optional directory to write generated .rs files",
    )
    parser.add_argument(
        "--wasm",
        action="store_true",
        help="Generate WASM-compatible Rust (default: native Rust)",
    )
    parser.add_argument(
        "--verbose",
        action="store_true",
        help="Print full tracebacks for failed conversions",
    )
    return parser.parse_args()


def convert_file(
    sbml_path: Path,
    output_dir: Optional[Path],
    wasm: bool,
    verbose: bool,
) -> ConversionResult:
    model_name = sbml_path.stem

    try:
        model_data = ParseSBMLFile(str(sbml_path))
        converter = SbmlToRustConverter(model_data)
        info = converter.get_model_info()

        with contextlib.redirect_stdout(io.StringIO()):
            rust_code = converter.convert(model_name, wasm=wasm)

        output_path = None
        if output_dir is not None:
            output_dir.mkdir(parents=True, exist_ok=True)
            output_path = output_dir / f"{model_name}.rs"
            output_path.write_text(rust_code, encoding="utf-8")

        return ConversionResult(
            file=sbml_path.name,
            status="OK",
            species=info["num_species"],
            reactions=info["num_reactions"],
            rust_chars=len(rust_code),
            output_path=str(output_path) if output_path else None,
        )
    except Exception as exc:
        if verbose:
            traceback.print_exc()
        return ConversionResult(
            file=sbml_path.name,
            status="FAIL",
            error=str(exc),
        )


def print_summary(results: List[ConversionResult]) -> None:
    ok = sum(1 for r in results if r.status == "OK")
    total = len(results)

    print(f"\n=== SBML to Rust Conversion: {ok}/{total} succeeded ===\n")
    print(f"{'File':<35} {'Status':<6} {'Species':<8} {'Reactions':<10} {'Rust chars'}")
    print("-" * 85)

    for result in results:
        if result.status == "OK":
            print(
                f"{result.file:<35} {result.status:<6} "
                f"{result.species:<8} {result.reactions:<10} {result.rust_chars}"
            )
        else:
            print(f"{result.file:<35} {result.status:<6} {'-':<8} {'-':<10} -")

    failures = [r for r in results if r.status == "FAIL"]
    if failures:
        print(f"\n--- Failed files ({len(failures)}) ---")
        for result in failures:
            print(f"  {result.file}: {result.error}")


def main() -> int:
    args = parse_args()
    input_dir = args.input

    if not input_dir.is_dir():
        print(f"Error: input directory not found: {input_dir}", file=sys.stderr)
        return 1

    sbml_files = sorted(input_dir.glob("*.sbml"))
    if not sbml_files:
        print(f"Error: no .sbml files found in {input_dir}", file=sys.stderr)
        return 1

    results = [
        convert_file(path, args.output, args.wasm, args.verbose)
        for path in sbml_files
    ]
    print_summary(results)

    if args.output is not None:
        written = sum(1 for r in results if r.output_path is not None)
        print(f"\nWrote {written} Rust files to {args.output}")

    return 0 if all(r.status == "OK" for r in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
