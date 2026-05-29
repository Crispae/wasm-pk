# File: sbml_rust_generator/symbolic/sensitivity_builder.py
"""Computes parameter sensitivity matrix (∂f/∂p) for ODE systems.

The sensitivity matrix S[i,j] = ∂f_i/∂p_j captures how each ODE right-hand
side depends on each parameter. This is required by diffsol's forward
sensitivity solver (``rhs_sens_implicit``) and adjoint solver
(``rhs_adjoint_implicit``).
"""

import sympy
from typing import Dict, List, Tuple


class SensitivityBuilder:
    """Computes ∂f/∂p (parameter sensitivity) and related matrices."""

    def __init__(
        self,
        species_symbols: Dict[str, sympy.Symbol],
        species_list: List[str],
        param_order: List[str],
    ):
        """
        Args:
            species_symbols: name → SymPy symbol for each species
            species_list: ordered species names (defines state vector order)
            param_order: ordered parameter names that map to p[0], p[1], …
        """
        self.species_symbols = species_symbols
        self.species_list = species_list
        self.param_order = param_order
        self.param_symbols = {name: sympy.Symbol(name) for name in param_order}
        self.n_species = len(species_list)
        self.n_params = len(param_order)

    def compute_parameter_sensitivities(
        self, ode_system: List[sympy.Expr]
    ) -> Tuple[List[sympy.Expr], List[Tuple[int, int]]]:
        """Compute sparse ∂f_i/∂p_j for all (i, j).

        Returns:
            sens_elements: non-zero ∂f_i/∂p_j expressions
            sens_indices: (species_idx, param_idx) for each element
        """
        sens_elements: List[sympy.Expr] = []
        sens_indices: List[Tuple[int, int]] = []

        for i in range(self.n_species):
            for j in range(self.n_params):
                p_sym = self.param_symbols[self.param_order[j]]
                deriv = sympy.diff(ode_system[i], p_sym).doit()
                if deriv != 0:
                    sens_elements.append(deriv)
                    sens_indices.append((i, j))

        print(
            f"Sensitivity sparsity: {len(sens_elements)}"
            f"/{self.n_species * self.n_params} non-zero"
        )
        return sens_elements, sens_indices

    @staticmethod
    def transpose_sparse(
        elements: List[sympy.Expr],
        indices: List[Tuple[int, int]],
    ) -> Tuple[List[sympy.Expr], List[Tuple[int, int]]]:
        """Transpose a sparse matrix representation.

        Swaps (row, col) → (col, row) for use in adjoint closures
        (J^T·v and (∂f/∂p)^T·v).
        """
        t_elements = list(elements)
        t_indices = [(col, row) for row, col in indices]
        return t_elements, t_indices

    @staticmethod
    def inline_assignment_rules(
        ode_system: List[sympy.Expr],
        assignment_rules: List[Tuple[str, sympy.Expr]],
    ) -> List[sympy.Expr]:
        """Substitute all assignment-rule variables into ODE expressions.

        Static rules must already be in topological order. This builds a
        fully-resolved substitution map and applies it so that the resulting
        ODE expressions are purely in terms of species and raw parameters.
        """
        combined_subs: Dict[sympy.Symbol, sympy.Expr] = {}
        for var, expr in assignment_rules:
            resolved = expr.xreplace(combined_subs)
            combined_subs[sympy.Symbol(var)] = resolved

        if not combined_subs:
            return list(ode_system)

        return [expr.xreplace(combined_subs) for expr in ode_system]
