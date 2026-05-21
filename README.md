# SBML Rust Generator

A modular, object-oriented framework for converting SBML (Systems Biology Markup Language) models into optimized Rust code for WebAssembly pharmacokinetic simulations.

## Features

- **Modular Architecture**: Clean separation of concerns with dedicated modules for parsing, symbolic math, and code generation
- **SymPy Integration**: Symbolic differentiation and automatic Jacobian computation
- **CSE Optimization**: Common Subexpression Elimination for efficient code
- **Sparse Jacobian**: Automatic detection and optimization of sparse Jacobian matrices
- **WASM Compatible**: Generates Rust code ready for WebAssembly compilation
- **Type-Safe**: Uses Python dataclasses for type-safe model representation

## Architecture

```
sbml_rust_generator/
├── core/              # Abstract base classes
│   └── base.py       # Parser, CodeGenerator, ModelProcessor interfaces
├── models/            # Data models
│   └── sbml_model.py # Species, Parameter, Compartment, Reaction, etc.
├── parsers/           # Expression parsing
│   ├── expression_parser.py  # SBML to SymPy conversion
│   └── function_inliner.py   # User-defined function inlining
├── symbolic/          # Symbolic mathematics
│   ├── ode_builder.py       # ODE system construction
│   ├── jacobian_builder.py  # Jacobian computation
│   └── optimizer.py         # CSE and simplification
├── codegen/           # Code generation
│   ├── rust_printer.py      # Custom Rust printer for SymPy
│   ├── code_generator.py    # Code block generation
│   └── template_manager.py  # Rust file assembly
├── utils/             # Utilities
│   └── validators.py  # Identifier validation
└── facade.py          # Main API (SbmlToRustConverter)
```

## Installation

```bash
# Ensure you have the required dependencies
pip install -r requirements.txt

# The package is ready to use in-place
cd wasm-pk
```

## Quick Start

```python
from sbml_rust_generator import SbmlToRustConverter
from sbml_rust_generator.sbmlParser.parser import ParseSBMLFile

# 1. Parse SBML file
model_data = ParseSBMLFile("path/to/model.sbml")

# 2. Create converter
converter = SbmlToRustConverter(model_data)

# 3. Get model information
info = converter.get_model_info()
print(f"Species: {info['num_species']}")
print(f"Reactions: {info['num_reactions']}")

# 4. Validate model
if converter.validate_model():
    print("Model is valid")

# 5. Convert to Rust
rust_code = converter.convert("my_model")

# 6. Save output
with open("my_model.rs", "w") as f:
    f.write(rust_code)
```

## SBML to WASM Static Site Builder

The `sbml2wasm` command converts an SBML file into a deployable static site
built on top of the React/Vite boilerplate UI:

1. Parse SBML with libSBML.
2. Generate WASM-compatible Rust that exposes `simulate_experiment(config_json)`.
3. Compile Rust to WebAssembly with `wasm-pack`.
4. Drop the WASM artifacts into the React/Vite app at the project root.
5. Run `npm ci && npm run build` to produce a Vite `dist/` bundle.
6. Copy `dist/` to the output directory for GitHub Pages.

The React/Vite app must:

- Live in the same directory you point `--web-dir` at (or the current dir).
- Import the WASM module from the project root, e.g.
  `import init, { simulate_experiment, get_model_metadata } from "../../sbml_model.js"`.
- Honour the `VITE_BASE` env var if you want GitHub Pages project-site hosting:

  ```ts
  // vite.config.ts
  export default defineConfig({
    base: process.env.VITE_BASE ?? "/",
    // ...
  });
  ```

The generated WASM exposes:

- `simulate_experiment(config_json)` where `config_json` is:

  ```json
  {
    "start_time": 0,
    "end_time": 24,
    "num_points": 1000,
    "parameters": { "k1": 0.5, "k2": 1.0 },
    "events": [
      { "time": 1.0, "target": "A", "type": "add", "value": 5.0 }
    ],
    "periodic_events": [
      {
        "start_time": 0,
        "period": 8,
        "repetitions": 5,
        "target": "A",
        "type": "set",
        "value": 1.0
      }
    ]
  }
  ```

- `get_model_metadata()`, `get_species_info()`, `get_parameters_info()`,
  `get_default_parameters()`.

### Local CLI Usage

```bash
python scripts/sbml2wasm.py \
  --input ./model/model.sbml \
  --web-dir . \
  --output ./dist-site \
  --model-name sbml_model \
  --vite-base /my-repo/
```

Useful flags:

- `--keep-rust` copies the generated Rust file into the output dir.
- `--keep-wasm-in-web-dir` leaves the WASM artifacts in the web app directory
  (handy for `npm run dev`).
- `--skip-npm-install` skips `npm ci` for repeated local runs.

### Docker Builder Usage

Build the reusable builder image (Rust + wasm-pack + Python + Node.js):

```bash
docker build -t yourdockerhub/sbml-wasm-builder:latest .
```

Run it against a researcher repo that contains the SBML model and the React
app at the repo root:

```bash
docker run --rm \
  -e VITE_BASE=/my-repo/ \
  -v "$PWD:/workspace" \
  yourdockerhub/sbml-wasm-builder:latest \
  --input /workspace/model/model.sbml \
  --web-dir /workspace \
  --output /workspace/dist \
  --model-name sbml_model \
  --vite-base "$VITE_BASE"
```

The deployable static site is written to `dist/`.

### DockerHub Publishing

This repo includes `.github/workflows/docker-publish.yml`. To publish images
from GitHub Actions:

1. Create a DockerHub repository, for example `yourdockerhub/sbml-wasm-builder`.
2. Create a DockerHub access token.
3. Add these GitHub repository secrets:
   - `DOCKERHUB_USERNAME`
   - `DOCKERHUB_TOKEN`
4. Push to `main` for `latest`, or push a tag like `v0.1.0` for a versioned image.

### Researcher Repository Deployment

A researcher repository is a fork of the React/Vite boilerplate UI plus the
researcher's SBML file:

```text
model/
  model.sbml                 # researcher's SBML model
package.json                 # boilerplate React/Vite app
index.html
vite.config.ts               # must read base from process.env.VITE_BASE
src/
  hooks/useWasm.ts           # imports ../../sbml_model.js
  workers/simulation-worker.ts
  components/...
.github/
  workflows/
    deploy.yml               # see examples/researcher-repo/deploy.yml
```

Workflow:

1. Fork the boilerplate UI repository.
2. Replace `model/model.sbml` with the researcher's SBML file.
3. Copy `examples/researcher-repo/deploy.yml` to
   `.github/workflows/deploy.yml`, point it at your published Docker image.
4. Enable GitHub Pages on the repo with "GitHub Actions" as the source.
5. Push to `main` — the workflow compiles SBML → WASM → static React bundle
   and publishes it to `https://<owner>.github.io/<repo>/`.

## Usage Examples

### Basic Conversion

```python
from sbml_rust_generator import SbmlToRustConverter

# Load model data (from JSON or SBML parser)
model_data = {
    "species": {...},
    "parameters": {...},
    "reactions": {...}
}

converter = SbmlToRustConverter(model_data)
rust_code = converter.convert("pharmacokinetic_model")
```

### Working with Components

```python
from sbml_rust_generator import (
    SbmlExpressionParser,
    OdeSystemBuilder,
    JacobianBuilder,
    SymbolicOptimizer
)
import sympy

# Create symbols
species_syms = {
    "A": sympy.Symbol("A"),
    "B": sympy.Symbol("B")
}

# Parse expression
parser = SbmlExpressionParser(species_syms, {})
expr = parser.parse("k1 * A - k2 * B")

# Build ODE system
species_map = {"A": 0, "B": 1}
ode_builder = OdeSystemBuilder(species_map, parser)
ode_system = ode_builder.build_ode_system(reactions)

# Compute Jacobian
jac_builder = JacobianBuilder(species_syms, ["A", "B"])
jac_elements, indices = jac_builder.compute_sparse_jacobian(ode_system)

# Optimize
optimizer = SymbolicOptimizer(optimization_level=2)
replacements, reduced = optimizer.optimize(ode_system + jac_elements)
```

## API Reference

### Main Classes

#### `SbmlToRustConverter`

Main facade for SBML to Rust conversion.

**Methods:**
- `__init__(model_data: Dict)` - Initialize with SBML model data
- `convert(model_name: str) -> str` - Convert to Rust code
- `get_model_info() -> Dict` - Get model statistics
- `validate_model() -> bool` - Validate model consistency

#### `SbmlModel`

Data model for SBML components.

**Methods:**
- `from_dict(data: Dict) -> SbmlModel` - Create from dictionary
- `to_dict() -> Dict` - Convert to dictionary
- `validate() -> bool` - Validate model

#### `SbmlExpressionParser`

Parse SBML expressions to SymPy.

**Methods:**
- `parse(expression: str) -> sympy.Expr` - Parse expression

#### `OdeSystemBuilder`

Build ODE system from reactions.

**Methods:**
- `build_ode_system(reactions: Dict) -> List[sympy.Expr]` - Build ODEs

#### `JacobianBuilder`

Compute Jacobian matrices.

**Methods:**
- `compute_jacobian(ode_system: List) -> List[List]` - Full Jacobian
- `compute_sparse_jacobian(ode_system: List) -> Tuple` - Sparse Jacobian

#### `SymbolicOptimizer`

Optimize expressions with CSE.

**Methods:**
- `optimize(expressions: List) -> Tuple` - Apply CSE
- `optimize_combined(ode, jac) -> Tuple` - Optimize ODE and Jacobian together

## Testing

Run the test suite:

```bash
python -m pytest
```

The tests cover SBML parsing, MathML expression parsing, ODE construction,
Rust code generation, assignment rule ordering, and integration conversion.

## Benefits Over Monolithic Design

### Before (Monolithic)
- 576 lines in single file
- Tightly coupled components
- Difficult to test individual parts
- Hard to extend or reuse

### After (OOP/Modular)
- ~1500 lines across 15 well-organized modules
- Loose coupling with dependency injection
- Each component independently testable
- Easy to add new backends (C, Julia, Python)
- Clear separation of concerns

## Design Patterns Used

1. **Facade Pattern**: `SbmlToRustConverter` provides simple interface
2. **Strategy Pattern**: Abstract base classes allow swapping implementations
3. **Builder Pattern**: Step-by-step construction of Rust code
4. **Template Method**: Code generation follows consistent pipeline

## Performance

The refactored version maintains the same performance as the original:
- CSE optimization reduces redundant calculations
- Sparse Jacobian minimizes memory usage
- Generated Rust code is identical in efficiency

## Examples

### euromix Model Results

```
Species: 14
Parameters: 42
Compartments: 13
Reactions: 22
Functions: 3
Jacobian sparsity: 34/196 non-zero (17.3%)
CSE temporaries: 74
Generated code: ~18,600 chars
```

## Contributing

To add a new backend (e.g., C code generation):

1. Implement `CodeGenerator` interface
2. Create printer in `codegen/c_printer.py`
3. Create template manager in `codegen/c_template.py`
4. Update facade to support new backend



