"""Public package entry point for the SBML to Rust/WASM generator.

The repository directory is named ``wasm-pk`` for GitHub/project branding,
which is not a valid Python import name. This package exposes the existing
source tree under the stable import name ``sbml_rust_generator``.
"""

from pathlib import Path
from importlib import import_module

_SOURCE_ROOT = Path(__file__).resolve().parent.parent

# Let Python resolve submodules such as ``sbml_rust_generator.facade`` from the
# current source tree without requiring the repository directory to be renamed.
if str(_SOURCE_ROOT) not in __path__:
    __path__.append(str(_SOURCE_ROOT))

_facade = import_module(f"{__name__}.facade")
_models = import_module(f"{__name__}.models")
_parsers = import_module(f"{__name__}.parsers")
_symbolic = import_module(f"{__name__}.symbolic")
_codegen = import_module(f"{__name__}.codegen")
_utils = import_module(f"{__name__}.utils")

SbmlToRustConverter = _facade.SbmlToRustConverter
SbmlModel = _models.SbmlModel
Species = _models.Species
Parameter = _models.Parameter
Compartment = _models.Compartment
Reaction = _models.Reaction
FunctionDefinition = _models.FunctionDefinition
SbmlExpressionParser = _parsers.SbmlExpressionParser
FunctionInliner = _parsers.FunctionInliner
OdeSystemBuilder = _symbolic.OdeSystemBuilder
JacobianBuilder = _symbolic.JacobianBuilder
SymbolicOptimizer = _symbolic.SymbolicOptimizer
RustCodeGenerator = _codegen.RustCodeGenerator
CustomRustCodePrinter = _codegen.CustomRustCodePrinter
RustBlockGenerator = _codegen.RustBlockGenerator
IdentifierValidator = _utils.IdentifierValidator

__version__ = "1.0.0"

__all__ = [
    "SbmlToRustConverter",
    "SbmlModel",
    "Species",
    "Parameter",
    "Compartment",
    "Reaction",
    "FunctionDefinition",
    "SbmlExpressionParser",
    "FunctionInliner",
    "OdeSystemBuilder",
    "JacobianBuilder",
    "SymbolicOptimizer",
    "RustCodeGenerator",
    "CustomRustCodePrinter",
    "RustBlockGenerator",
    "IdentifierValidator",
]
