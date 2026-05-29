# File: sbml_rust_generator/facade.py
"""Main facade class for SBML to Rust conversion"""

import sympy
from typing import Dict, Any, List
from .models.sbml_model import SbmlModel
from .parsers.expression_parser import SbmlExpressionParser
from .symbolic.ode_builder import OdeSystemBuilder
from .symbolic.jacobian_builder import JacobianBuilder
from .symbolic.optimizer import SymbolicOptimizer
from .symbolic.assignment_processor import AssignmentRuleProcessor
from .codegen.code_generator import RustBlockGenerator
from .codegen.template_manager import RustTemplateManager
from .codegen.event_generator import EventCodeGenerator


class SbmlToRustConverter:
    """Main facade class for SBML to Rust conversion

    This class orchestrates the entire conversion pipeline:
    1. Parse SBML model data
    2. Build ODE system symbolically
    3. Compute Jacobian matrix
    4. Optimize with CSE
    5. Generate Rust code
    6. Assemble final file
    """

    def __init__(self, model_data: Dict[str, Any]):
        """Initialize converter with SBML model data

        Args:
            model_data: Dictionary containing SBML model (from JSON or parser)
        """
        # Store raw data
        self.model_data = model_data

        # Initialize model
        self.model = SbmlModel.from_dict(model_data)

        # Create mappings
        self.species_map = {s_id: i for i, s_id in enumerate(self.model.species.keys())}
        self.species_list = list(self.model.species.keys())

        self.params_map = {p_id: p.value for p_id, p in self.model.parameters.items()}

        self.compartments_map = {
            c_id: c.size for c_id, c in self.model.compartments.items()
        }

        # Create symbols
        self.sym_species = {s: sympy.Symbol(s) for s in self.species_list}
        self.sym_params = {p: sympy.Symbol(p) for p in self.params_map}
        self.sym_compartments = {c: sympy.Symbol(c) for c in self.compartments_map}

        # Setup components
        self._setup_components()

    def _setup_components(self):
        """Initialize all pipeline components"""
        # Create parsing context
        context = {}
        context.update(self.sym_species)
        context.update(self.sym_params)
        context.update(self.sym_compartments)
        context["time"] = sympy.Symbol("t")
        context["t"] = sympy.Symbol("t")

        # Get functions as dict
        functions_dict = {
            f_id: {"arguments": f.arguments, "mathString": f.math_string}
            for f_id, f in self.model.functions.items()
        }

        # Initialize components
        self.expression_parser = SbmlExpressionParser(context, functions_dict)
        self.assignment_processor = AssignmentRuleProcessor(self.expression_parser)
        self.ode_builder = OdeSystemBuilder(self.species_map, self.expression_parser)
        self.jacobian_builder = JacobianBuilder(self.sym_species, self.species_list)
        self.optimizer = SymbolicOptimizer(optimization_level=2)
        self.code_generator = RustBlockGenerator()
        self.event_generator = EventCodeGenerator(
            self.code_generator, self.expression_parser
        )
        self.template_manager = RustTemplateManager()

    def convert(self, model_name: str = "sbml_model", wasm: bool = True,
                features: list = None) -> str:
        """Main conversion method

        Args:
            model_name: Name for the generated Rust module
            wasm: If True, generate WASM-compatible code (browser).
                  If False, generate native Rust code.
            features: Optional list of extra capabilities to generate.
                Supported values:

                * ``"sensitivity"`` – adds ``simulate_sensitivity()``
                * ``"reverse_dosimetry"`` – adds ``reverse_dosimetry()``

        Returns:
            Complete Rust source code as string
        """
        features = features or []

        # 1. Process assignment rules
        print("Processing assignment rules...")
        assignment_rules = self.assignment_processor.process(self.model_data)
        print(f"Found {len(assignment_rules)} assignment rules")

        # 1b. Split assignment rules into static (parameter-only) and dynamic
        # (transitively species-dependent). Dynamic rules are substituted into
        # the ODE so that:
        #   - Species references resolve inside the rhs/jac closures.
        #   - The Jacobian sees the true species dependency (sympy.diff is exact
        #     instead of returning 0 for an opaque assignment-rule Symbol).
        #   - CSE deduplicates shared subexpressions across rate laws.
        static_assignment_rules, dynamic_subs = self._split_assignment_rules(
            assignment_rules
        )
        print(
            f"Assignment rules: {len(static_assignment_rules)} static, "
            f"{len(dynamic_subs)} dynamic (inlined into ODE)"
        )

        # 2. Build ODE system
        print("Building ODE system...")
        ode_system = self.ode_builder.build_ode_system(self.model_data["reactions"])

        if dynamic_subs:
            ode_system = [expr.xreplace(dynamic_subs) for expr in ode_system]

        # 3. Compute Jacobian
        jacobian_elements, jac_indices = self.jacobian_builder.compute_sparse_jacobian(
            ode_system
        )

        # 4. Optimize expressions (combined optimization)
        replacements, reduced_ode, reduced_jac = self.optimizer.optimize_combined(
            ode_system, jacobian_elements
        )

        # 5. Generate code blocks (only static rules are emitted at outer scope;
        # dynamic rules are already inlined into the ODE/Jacobian)
        code_blocks = self._generate_code_blocks(
            replacements, reduced_ode, reduced_jac, jac_indices,
            static_assignment_rules, model_name, wasm,
            all_assignment_vars={var for var, _ in assignment_rules},
        )

        # 5b. Sensitivity / reverse-dosimetry blocks
        want_sens = ("sensitivity" in features
                     or "reverse_dosimetry" in features)
        if want_sens:
            sens_blocks = self._generate_sensitivity_blocks(
                ode_system, assignment_rules, wasm,
            )
            code_blocks.update(sens_blocks)

        # 6. Assemble base Rust file (simulate_experiment + metadata)
        rust_code = self.template_manager.assemble_rust_file(
            model_name, code_blocks, wasm=wasm
        )

        # 6b. Append extra features
        if want_sens:
            rust_code = rust_code.replace(
                "use diffsol::{OdeBuilder, OdeSolverMethod, OdeSolverStopReason, Vector};\n",
                "use diffsol::{OdeBuilder, OdeSolverMethod, OdeSolverStopReason, Vector};\n"
                "use diffsol::SensitivitiesOdeSolverMethod;\n",
            )

        if "sensitivity" in features:
            rust_code += self.template_manager.render_sensitivity_structs()
            rust_code += self.template_manager.render_sensitivity_function(
                code_blocks, wasm
            )

        if "reverse_dosimetry" in features:
            rust_code += self.template_manager.render_reverse_dosimetry_structs()
            rust_code += self.template_manager.render_reverse_dosimetry_function(
                code_blocks, wasm
            )

        return rust_code

    def _merge_outer_assignments(self, static_rules, initial_assignments):
        """Topologically merge static assignment rules with initial assignments.

        Both classes of "rule" produce a single ``let X = expr;`` line at outer
        scope, and the SBML spec allows the two to reference each other in
        either direction (an initial assignment can read the value of an
        assignment-rule variable and vice versa). The only safe way to emit
        them is as a single dependency-ordered block.

        Returns a list of ``(variable, sympy_expr)`` tuples in dependency
        order. Static-rule entries already arrive in topological order from
        ``AssignmentRuleProcessor``; initial assignments are parsed here and
        merged into the same graph.
        """
        parsed: Dict[str, sympy.Expr] = {var: expr for var, expr in static_rules}

        for ia in initial_assignments.values():
            variable = ia.get("variable")
            math_ml = ia.get("math")
            if not variable or not math_ml:
                continue
            if variable in parsed:
                continue
            try:
                parsed[variable] = self.expression_parser.parse(math_ml)
            except Exception as exc:
                print(
                    f"Warning: failed to parse initial assignment for {variable}: {exc}"
                )

        if not parsed:
            return []

        dependencies: Dict[str, set] = {}
        for var, expr in parsed.items():
            deps = {str(sym) for sym in expr.free_symbols if str(sym) in parsed and str(sym) != var}
            dependencies[var] = deps

        in_degree = {var: len(deps) for var, deps in dependencies.items()}
        queue = [var for var, degree in in_degree.items() if degree == 0]
        ordered: List[str] = []

        while queue:
            current = queue.pop(0)
            ordered.append(current)
            for var, deps in dependencies.items():
                if current in deps:
                    in_degree[var] -= 1
                    if in_degree[var] == 0:
                        queue.append(var)

        if len(ordered) != len(parsed):
            remaining = [v for v in parsed if v not in ordered]
            print(
                "Warning: circular dependency between assignment rules and "
                f"initial assignments: {remaining}; emitting in best-effort order."
            )
            ordered.extend(remaining)

        return [(var, parsed[var]) for var in ordered]

    def _split_assignment_rules(self, assignment_rules):
        """Split assignment rules into static and dynamic groups."""
        species_symbols = set(self.sym_species.values())
        static_rules = []
        dynamic_subs: Dict[sympy.Symbol, sympy.Expr] = {}

        for var, expr in assignment_rules:
            free = expr.free_symbols
            depends_on_species = any(sym in species_symbols for sym in free)
            depends_on_dynamic = any(sym in dynamic_subs for sym in free)
            if depends_on_species or depends_on_dynamic:
                expanded = expr.xreplace(dynamic_subs) if dynamic_subs else expr
                dynamic_subs[sympy.Symbol(var)] = expanded
            else:
                static_rules.append((var, expr))

        return static_rules, dynamic_subs

    def _generate_sensitivity_blocks(
        self, ode_system, assignment_rules, wasm,
    ) -> Dict[str, str]:
        """Build the code blocks needed by sensitivity / reverse-dosimetry.

        The sensitivity closures require parameters to flow through diffsol's
        ``p`` vector (not captured from outer scope). This method:

        1. Inlines *all* assignment rules into the ODE so expressions depend
           only on species and raw parameters.
        2. Computes df/dp symbolically.
        3. Generates Rust closure bodies that read parameters from ``p[i]``.
        """
        from .symbolic.sensitivity_builder import SensitivityBuilder

        # Determine parameter order (filtered params + compartments)
        initial_assignments = self.model_data.get("initialAssignments", {})
        assigned_vars = {var for var, _ in assignment_rules}
        initial_assigned_vars = {
            ia.get("variable") for ia in initial_assignments.values()
            if ia.get("variable")
        }
        all_assigned_vars = assigned_vars | initial_assigned_vars

        filtered_params = {
            k: v for k, v in self.params_map.items()
            if k not in all_assigned_vars
        }
        filtered_compartments = {
            k: v for k, v in self.compartments_map.items()
            if k not in all_assigned_vars
        }

        param_order = list(filtered_params.keys()) + [
            c for c in filtered_compartments if c not in filtered_params
        ]
        param_defaults = {**filtered_params, **filtered_compartments}

        # Parse initial assignments so they can be inlined alongside rules
        ia_parsed = []
        for ia in initial_assignments.values():
            variable = ia.get("variable")
            math_ml = ia.get("math")
            if not variable or not math_ml:
                continue
            try:
                ia_parsed.append(
                    (variable, self.expression_parser.parse(math_ml))
                )
            except Exception:
                pass

        # Inline ALL assignment rules AND initial assignments into ODE
        all_rules = list(assignment_rules) + ia_parsed
        sens_ode = SensitivityBuilder.inline_assignment_rules(
            ode_system, all_rules
        )

        # Compute df/dp
        print("Computing parameter sensitivities...")
        sens_builder = SensitivityBuilder(
            self.sym_species, self.species_list, param_order
        )
        sens_elements, sens_indices = (
            sens_builder.compute_parameter_sensitivities(sens_ode)
        )

        # Re-compute Jacobian on the fully-inlined ODE
        sens_jac_elements, sens_jac_indices = (
            self.jacobian_builder.compute_sparse_jacobian(sens_ode)
        )

        # CSE the sensitivity + ODE + Jacobian together
        all_exprs = list(sens_ode) + list(sens_jac_elements) + list(sens_elements)
        sens_replacements, reduced_all = self.optimizer.optimize(all_exprs)

        n_ode = len(sens_ode)
        n_jac = len(sens_jac_elements)
        reduced_sens_ode = reduced_all[:n_ode]
        reduced_sens_jac = reduced_all[n_ode:n_ode + n_jac]
        reduced_sens_mat = reduced_all[n_ode + n_jac:]

        # Generate code blocks
        species_initial_amounts = {
            s_id: species.initial_amount
            for s_id, species in self.model.species.items()
        }

        blocks: Dict[str, str] = {}
        blocks["sens_param_order"] = param_order
        blocks["sens_species_list"] = self.species_list

        blocks["sens_p_build"] = self.code_generator.generate_p_vector_extraction(
            param_order, param_defaults
        )
        blocks["sens_p_extract"] = (
            self.code_generator.generate_p_extract_inside_closure(param_order)
        )
        blocks["sens_species_extract"] = (
            self.code_generator.generate_species_extraction(self.species_map)
        )
        blocks["sens_temp_vars"] = self.code_generator.generate_temp_vars(
            sens_replacements
        )
        blocks["sens_rhs_block"] = self.code_generator.generate_derivatives(
            reduced_sens_ode
        )
        blocks["sens_jac_block"] = self.code_generator.generate_jacobian(
            reduced_sens_jac, sens_jac_indices
        )
        blocks["sens_closure_body"] = (
            self.code_generator.generate_sensitivity_closure(
                reduced_sens_mat, sens_indices, [], len(self.species_list)
            )
        )

        # Init function (reads initial amounts; does NOT depend on p)
        blocks["sens_init_block"] = self.code_generator.generate_init_function(
            self.species_list, self.species_map, species_initial_amounts
        ).replace("let init =", "let init_fn =")

        blocks["sens_assignment_rules"] = ""

        return blocks

    def _generate_code_blocks(
        self, replacements, reduced_ode, reduced_jac, jac_indices, assignment_rules, model_name, wasm,
        all_assignment_vars=None,
    ) -> Dict[str, str]:
        """Generate all code blocks needed for the template"""
        assigned_vars = all_assignment_vars or {var for var, _ in assignment_rules}

        initial_assignments = self.model_data.get("initialAssignments", {})
        initial_assigned_vars = {ia.get("variable") for ia in initial_assignments.values() if ia.get("variable")}
        all_assigned_vars = assigned_vars | initial_assigned_vars

        merged_outer_assignments = self._merge_outer_assignments(
            assignment_rules, initial_assignments
        )

        filtered_params = {
            k: v for k, v in self.params_map.items() if k not in all_assigned_vars
        }
        filtered_compartments = {
            k: v for k, v in self.compartments_map.items() if k not in all_assigned_vars
        }

        species_initial_amounts = {
            s_id: species.initial_amount
            for s_id, species in self.model.species.items()
        }

        species_fields, param_fields = self.template_manager.generate_struct_fields(
            self.species_list, filtered_params, filtered_compartments, species_initial_amounts
        )

        code_blocks = {
            "species_fields": species_fields,
            "param_fields": param_fields,
            "param_extract": self.code_generator.generate_parameter_extraction(
                filtered_params, filtered_compartments
            ),
            "assignment_rules": self.code_generator.generate_assignment_rules(
                merged_outer_assignments
            ),
            "initial_assignments": "",
            "species_extract": self.code_generator.generate_species_extraction(
                self.species_map
            ),
            "temp_vars": self.code_generator.generate_temp_vars(replacements),
            "rhs_block": self.code_generator.generate_derivatives(reduced_ode),
            "jac_block": self.code_generator.generate_jacobian(
                reduced_jac, jac_indices
            ),
            "init_block": self.code_generator.generate_init_function(
                self.species_list, self.species_map, species_initial_amounts
            ),
            "result_vectors_init": self.code_generator.generate_result_vectors_init(
                self.species_list
            ),
            "initial_pushes": self.code_generator.generate_result_pushes(
                self.species_list, indent="    "
            ),
            "loop_pushes": self.code_generator.generate_result_pushes(
                self.species_list, indent="                "
            ),
            "map_inserts": self.code_generator.generate_hashmap_inserts(
                self.species_list
            ),
            "n_species": len(self.species_list),
            "gut_idx": self.species_map.get("QGut", 5),
            "species_index_map": dict(self.species_map),
        }

        code_blocks["metadata_functions"] = self.code_generator.generate_metadata_functions(
            model_name,
            self.species_list,
            species_initial_amounts,
            filtered_params,
            filtered_compartments,
            wasm
        )

        events = self.model_data.get("events", {})
        if events:
            print(f"Generating event handling for {len(events)} events...")
            event_components = self.event_generator.generate_event_handling(
                events, self.species_map
            )
            code_blocks.update(event_components)

        return code_blocks

    def get_model_info(self) -> Dict[str, Any]:
        """Get information about the loaded model"""
        return {
            "num_species": len(self.model.species),
            "num_parameters": len(self.model.parameters),
            "num_compartments": len(self.model.compartments),
            "num_reactions": len(self.model.reactions),
            "num_functions": len(self.model.functions),
            "species_list": self.species_list,
        }

    def validate_model(self) -> bool:
        """Validate the model"""
        return self.model.validate()
