# AGENTS.md

## Cursor Cloud specific instructions

This is a Python-based SBML-to-Rust code generator for pharmacokinetic models. It is a build tool / CLI, not a long-running service.

### Quick reference

| Action | Command |
|---|---|
| Install deps | `pip install -r requirements.txt` |
| Run tests | `python3 -m pytest` (108 tests, ~0.2 s) |
| Run tests verbose | `python3 -m pytest -v` |
| Run with coverage | `python3 -m pytest --cov=. --cov-report=html` |

### Key notes

- **No linter config** is committed to the repo (no pyproject.toml, .flake8, ruff.toml, etc.). You can use `python3 -m py_compile <file>` to check syntax.
- **`python` is not on PATH** — always use `python3` (or `python3 -m pytest`).
- `~/.local/bin` must be on PATH for pytest/coverage CLIs installed via `pip install --user`. The update script handles this.
- **wasm-pack** (`curl https://rustwasm.github.io/wasm-pack/installer/init.sh -sSf | sh`) is needed only when testing WASM compilation via `build_wasm.sh`. It is not required for the core Python test suite.
- The Rust toolchain (rustc/cargo) is pre-installed in the VM but only needed for WASM builds, not for the Python tests.
- Sample SBML models live in `data/` — use `data/PBPK_BPA_model_corrected.sbml` (small) or `data/euromix.sbml` (large, 14 species) for manual testing.
- To run a quick end-to-end smoke test: parse an SBML file, create an `SbmlToRustConverter`, call `.convert("model_name")`, and inspect the returned Rust string.
