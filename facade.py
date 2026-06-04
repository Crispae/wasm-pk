# File: sbml_rust_generator/facade.py
"""Main facade class for SBML to Rust conversion"""

import sympy
from typing import Dict, Any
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

        # Full species list (used for metadata / UI), independent of which
        # species actually participate in the ODE state vector.
        self.species_list = list(self.model.species.keys())

        self.params_map = {p_id: p.value for p_id, p in self.model.parameters.items()}

        self.compartments_map = {
            c_id: c.size for c_id, c in self.model.compartments.items()
        }

        # The integrator state vector generalises "species": it is the set of
        # variables that have a time derivative. This is species driven by
        # reactions/rate rules plus any parameter/compartment promoted to a
        # state variable by a rate rule. See ``_compute_state_variables``.
        self.state_list = self._compute_state_variables()
        self.state_map = {name: i for i, name in enumerate(self.state_list)}

        # Symbols for every identifier so the expression parser can resolve
        # references regardless of role (species, parameter, compartment).
        self.sym_species = {s: sympy.Symbol(s) for s in self.species_list}
        self.sym_params = {p: sympy.Symbol(p) for p in self.params_map}
        self.sym_compartments = {c: sympy.Symbol(c) for c in self.compartments_map}
        # Symbols for the state vector (a subset/superset of species).
        self.sym_state = {name: sympy.Symbol(name) for name in self.state_list}

        # Backwards-compatible alias: several call sites historically used
        # ``species_map`` to mean "state index map".
        self.species_map = self.state_map

        # Setup components
        self._setup_components()

    def _compute_state_variables(self):
        """Determine the ODE state vector generically from SBML semantics.

        A variable has a time derivative (is a state variable) iff:
          - it is a species that is not an assignment-rule target and is either
            non-boundary or driven by a rate rule; or
          - it is a parameter/compartment that is the target of a rate rule
            (promoted to a state variable, e.g. cumulative-dose accumulators).

        Returns an ordered list: kept species first (preserving SBML order),
        then promoted parameters/compartments in rate-rule declaration order.
        """
        rate_targets = set(self.model.rate_rules.keys())
        assign_targets = self.model.assignment_rule_targets

        state: list = []
        for s_id, species in self.model.species.items():
            if s_id in assign_targets:
                # Determined algebraically; not an integrated state.
                continue
            if species.boundary_condition and s_id not in rate_targets:
                # Boundary species without a rate rule is held constant.
                continue
            state.append(s_id)

        # Promote any non-species variable that has a rate rule.
        for var in self.model.rate_rules.keys():
            if var in self.model.species:
                continue
            if var in self.params_map or var in self.compartments_map:
                state.append(var)

        return state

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
        # ODE/Jacobian operate over the full state vector (species + promoted
        # parameters/compartments), not just species.
        self.ode_builder = OdeSystemBuilder(self.state_map, self.expression_parser)
        self.jacobian_builder = JacobianBuilder(self.sym_state, self.state_list)
        self.optimizer = SymbolicOptimizer(optimization_level=2)
        self.code_generator = RustBlockGenerator()
        self.event_generator = EventCodeGenerator(
            self.code_generator, self.expression_parser
        )
        self.template_manager = RustTemplateManager()

    def convert(self, model_name: str = "sbml_model", wasm: bool = True) -> str:
        """Main conversion method

        Args:
            model_name: Name for the generated Rust module
            wasm: If True, generate WASM-compatible code (browser). If False, generate native Rust code.

        Returns:
            Complete Rust source code as string
        """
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

        # 2. Build ODE system. Reactions supply fluxes; rate rules directly
        # define d(variable)/dt and take precedence over flux for their target.
        print("Building ODE system...")
        rate_rule_math = {
            var: rr.math for var, rr in self.model.rate_rules.items()
        }
        boundary_species = {
            s_id for s_id, sp in self.model.species.items() if sp.boundary_condition
        }
        ode_system = self.ode_builder.build_ode_system(
            self.model_data.get("reactions", {}),
            rate_rules=rate_rule_math,
            boundary_species=boundary_species,
        )

        if dynamic_subs:
            ode_system = [expr.xreplace(dynamic_subs) for expr in ode_system]

        # Stash for downstream stats / regression checks.
        self._last_ode_system = ode_system

        # 3. Compute Jacobian
        jacobian_elements, jac_indices = self.jacobian_builder.compute_sparse_jacobian(
            ode_system
        )
        self._last_jac_indices = jac_indices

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

        # 6. Assemble final Rust file
        return self.template_manager.assemble_rust_file(
            model_name, code_blocks, wasm=wasm
        )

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
                # Static assignment rule wins — it must hold at all t including
                # the initial point, so the initial assignment is redundant.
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
            # Cycle detected — fall back to original order so we still emit
            # something useful and surface a diagnostic.
            remaining = [v for v in parsed if v not in ordered]
            print(
                "Warning: circular dependency between assignment rules and "
                f"initial assignments: {remaining}; emitting in best-effort order."
            )
            ordered.extend(remaining)

        return [(var, parsed[var]) for var in ordered]

    def _split_assignment_rules(self, assignment_rules):
        """Split assignment rules into static and dynamic groups.

        A rule is *dynamic* if its expression transitively depends on the
        integrator state (any state variable), on simulation time ``t``, or on
        another dynamic rule. Dynamic rules are returned as a substitution
        mapping ``{Symbol(var): expanded_expr}`` where each expression has
        already had previously-seen dynamic rules substituted into it, so a
        single ``xreplace`` pass on the ODE expressions fully resolves every
        dynamic reference.

        Static rules depend only on constants/parameters and are safe to emit
        once at outer scope (after ``initial_assignments``). Anything touching
        state or time must instead be evaluated inside the RHS/Jacobian
        closures, where ``y[...]`` and ``t`` are in scope.
        """
        state_symbols = set(self.sym_state.values())
        t_sym = self.expression_parser.context.get("t", sympy.Symbol("t"))
        static_rules = []
        dynamic_subs: Dict[sympy.Symbol, sympy.Expr] = {}

        for var, expr in assignment_rules:
            free = expr.free_symbols
            depends_on_state = any(sym in state_symbols for sym in free)
            depends_on_time = t_sym in free
            depends_on_dynamic = any(sym in dynamic_subs for sym in free)
            if depends_on_state or depends_on_time or depends_on_dynamic:
                expanded = expr.xreplace(dynamic_subs) if dynamic_subs else expr
                dynamic_subs[sympy.Symbol(var)] = expanded
            else:
                static_rules.append((var, expr))

        return static_rules, dynamic_subs

    def _generate_code_blocks(
        self, replacements, reduced_ode, reduced_jac, jac_indices, assignment_rules, model_name, wasm,
        all_assignment_vars=None,
    ) -> Dict[str, str]:
        """Generate all code blocks needed for the template

        Args:
            replacements: CSE replacements
            reduced_ode: Reduced ODE expressions
            reduced_jac: Reduced Jacobian expressions
            jac_indices: Jacobian sparsity indices
            assignment_rules: List of (variable, expression) tuples for assignment rules

        Returns:
            Dictionary with all code block components
        """
        # Exclude every variable that is computed elsewhere from the parameter
        # struct: dynamic assignment rules are inlined into the ODE, static
        # rules emit at outer scope, and initial assignments are merged into
        # the same outer-scope block. ``all_assignment_vars`` is the union of
        # static + dynamic rule vars so dynamic-rule variables stay filtered
        # even though only static rules are passed into this method.
        assigned_vars = all_assignment_vars or {var for var, _ in assignment_rules}

        initial_assignments = self.model_data.get("initialAssignments", {})
        initial_assigned_vars = {ia.get("variable") for ia in initial_assignments.values() if ia.get("variable")}
        all_assigned_vars = assigned_vars | initial_assigned_vars

        # State variables (species + promoted params/compartments) are computed
        # inside the closures as ``y[idx]``; they must never be emitted as
        # outer-scope parameter lookups or as outer ``let`` bindings.
        state_set = set(self.state_list)

        # Merge static assignment rules with initial assignments and
        # topologically sort the combined set. SBML allows interleaved
        # dependencies between the two (an initial assignment may use a value
        # computed by an assignment rule and vice versa), so a single combined
        # ordering is the only safe way to emit them at outer scope.
        merged_outer_assignments = [
            (var, expr)
            for var, expr in self._merge_outer_assignments(
                assignment_rules, initial_assignments
            )
            if var not in state_set
        ]

        # Filter params and compartments to exclude assigned variables and any
        # variable promoted into the state vector.
        excluded = all_assigned_vars | state_set
        filtered_params = {
            k: v for k, v in self.params_map.items() if k not in excluded
        }
        filtered_compartments = {
            k: v for k, v in self.compartments_map.items() if k not in excluded
        }

        # Extract species initial amounts from model
        species_initial_amounts = {
            s_id: species.initial_amount
            for s_id, species in self.model.species.items()
        }

        # Initial values for the full state vector. Species use their initial
        # amount; promoted parameters/compartments seed from their default.
        state_initial_values = {}
        for name in self.state_list:
            if name in self.model.species:
                state_initial_values[name] = species_initial_amounts.get(name, 0.0)
            elif name in self.params_map:
                state_initial_values[name] = self.params_map.get(name)
            elif name in self.compartments_map:
                state_initial_values[name] = self.compartments_map.get(name)
            else:
                state_initial_values[name] = 0.0

        # Generate struct fields (with initial amount options)
        species_fields, param_fields = self.template_manager.generate_struct_fields(
            self.species_list, filtered_params, filtered_compartments, species_initial_amounts
        )

        # Generate code blocks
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
                self.state_map
            ),
            "temp_vars": self.code_generator.generate_temp_vars(replacements),
            "rhs_block": self.code_generator.generate_derivatives(reduced_ode),
            "jac_block": self.code_generator.generate_jacobian(
                reduced_jac, jac_indices
            ),
            "init_block": self.code_generator.generate_init_function(
                self.state_list, self.state_map, state_initial_values
            ),
            "result_vectors_init": self.code_generator.generate_result_vectors_init(
                self.state_list
            ),
            "initial_pushes": self.code_generator.generate_result_pushes(
                self.state_list, indent="    "
            ),
            "loop_pushes": self.code_generator.generate_result_pushes(
                self.state_list, indent="                "
            ),
            "map_inserts": self.code_generator.generate_hashmap_inserts(
                self.state_list
            ),
            "n_species": len(self.state_list),
            "gut_idx": self.state_map.get("QGut", 0),  # Default to 0 if not found
            "species_index_map": dict(self.state_map),
        }

        # Add metadata functions for UI/tools
        code_blocks["metadata_functions"] = self.code_generator.generate_metadata_functions(
            model_name,
            self.species_list,
            species_initial_amounts,
            filtered_params,
            filtered_compartments,
            wasm
        )

        # Add event handling if events exist
        events = self.model_data.get("events", {})
        if events:
            print(f"Generating event handling for {len(events)} events...")
            event_components = self.event_generator.generate_event_handling(
                events, self.species_map
            )
            code_blocks.update(event_components)

        return code_blocks

    def get_model_info(self) -> Dict[str, Any]:
        """Get information about the loaded model

        Returns:
            Dictionary with model statistics
        """
        return {
            "num_species": len(self.model.species),
            "num_parameters": len(self.model.parameters),
            "num_compartments": len(self.model.compartments),
            "num_reactions": len(self.model.reactions),
            "num_functions": len(self.model.functions),
            "num_rate_rules": len(self.model.rate_rules),
            "num_state": len(self.state_list),
            "species_list": self.species_list,
            "state_list": list(self.state_list),
        }

    def get_ode_stats(self) -> Dict[str, Any]:
        """Return dynamics statistics from the most recent ``convert`` call.

        Used by the regression harness to catch the "silent all-zero ODE"
        failure mode (e.g. rate-rule-only models whose rate rules were never
        wired into the system).

        Returns:
            Dict with ``n_state``, ``nonzero_rhs`` (number of state equations
            whose RHS is not identically zero) and ``nonzero_jac`` (number of
            non-zero Jacobian entries).
        """
        ode_system = getattr(self, "_last_ode_system", None)
        jac_indices = getattr(self, "_last_jac_indices", None)
        if ode_system is None:
            raise RuntimeError("get_ode_stats() called before convert()")

        nonzero_rhs = sum(1 for expr in ode_system if expr != 0)
        return {
            "n_state": len(self.state_list),
            "nonzero_rhs": nonzero_rhs,
            "nonzero_jac": len(jac_indices) if jac_indices is not None else 0,
        }

    def validate_model(self) -> bool:
        """Validate the model

        Returns:
            True if model is valid
        """
        return self.model.validate()
