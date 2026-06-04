# File: sbml_rust_generator/symbolic/ode_builder.py
"""Builds ODE system from SBML model reactions"""

import sympy
from typing import Dict, List, Tuple, Any
from ..core.base import ModelProcessor
from ..parsers.expression_parser import SbmlExpressionParser


class OdeSystemBuilder(ModelProcessor):
    """Builds the ODE system from SBML reactions and rate rules"""

    def __init__(self, species_map: Dict[str, int], parser: SbmlExpressionParser):
        """Initialize ODE system builder

        Args:
            species_map: Dictionary mapping state-variable IDs to indices. This
                is the integrator state vector (species plus any parameter or
                compartment promoted by a rate rule), not just species.
            parser: Expression parser for rate laws / rate rules
        """
        self.species_map = species_map
        self.parser = parser
        self.n_species = len(species_map)

    def process(self, model_data: Dict[str, Any]) -> List[sympy.Expr]:
        """Build ODE system from reactions

        Args:
            model_data: Dictionary containing model data with 'reactions' key

        Returns:
            List of SymPy expressions representing dy/dt for each state variable
        """
        return self.build_ode_system(model_data.get("reactions", {}))

    def build_ode_system(
        self,
        reactions: Dict[str, Any],
        rate_rules: Dict[str, Any] = None,
        boundary_species: set = None,
    ) -> List[sympy.Expr]:
        """Build differential equations from reactions and rate rules.

        For each reaction, contributions are added to state rates based on
        stoichiometry (products positive, reactants negative). Boundary-
        condition species do not receive reaction contributions (their amount
        is governed externally, e.g. by a rate rule or held constant).

        Rate rules directly define ``d(variable)/dt`` and take precedence: a
        rate rule on a state variable REPLACES any reaction-derived flux for
        that variable (SBML guarantees a variable is not driven by both).

        Args:
            reactions: Dictionary of reactions with rate laws
            rate_rules: Optional mapping ``{variable: math}`` for rate rules
            boundary_species: Optional set of species IDs with
                ``boundaryCondition=true`` (excluded from reaction flux)

        Returns:
            List of dy/dt expressions, one per state variable

        Example:
            For reaction: A + B -> C with rate k*A*B
            - dy_dt[A] -= k*A*B
            - dy_dt[B] -= k*A*B
            - dy_dt[C] += k*A*B
        """
        rate_rules = rate_rules or {}
        boundary_species = boundary_species or set()

        # Initialize all rates to zero (use distinct objects, not a shared one)
        dy_dt = [sympy.Float(0.0) for _ in range(self.n_species)]

        print("Parsing reactions...")
        for rxn_id, rxn in reactions.items():
            try:
                # Parse the rate law expression
                rate_expr = self.parser.parse(rxn.get("rateLaw", "0"))

                # Add contributions from reactants (negative stoichiometry)
                for stoich, species_id in rxn.get("reactants", []):
                    if species_id in boundary_species:
                        continue
                    if species_id in self.species_map:
                        idx = self.species_map[species_id]
                        dy_dt[idx] -= stoich * rate_expr

                # Add contributions from products (positive stoichiometry)
                for stoich, species_id in rxn.get("products", []):
                    if species_id in boundary_species:
                        continue
                    if species_id in self.species_map:
                        idx = self.species_map[species_id]
                        dy_dt[idx] += stoich * rate_expr

            except Exception as e:
                print(f"Failed to process reaction {rxn_id}: {e}")
                raise e

        # Overlay rate rules: each rate rule fully defines its variable's
        # derivative and overrides any accumulated reaction flux.
        if rate_rules:
            print("Parsing rate rules...")
            for variable, math in rate_rules.items():
                if variable not in self.species_map:
                    # Rate rule targets a variable that is not in the state
                    # vector; nothing to integrate (should not happen because
                    # such variables are promoted to state before this point).
                    continue
                try:
                    rate_expr = self.parser.parse(math if math is not None else "0")
                except Exception as e:
                    print(f"Failed to process rate rule for {variable}: {e}")
                    raise e
                dy_dt[self.species_map[variable]] = rate_expr

        return dy_dt

    def get_species_count(self) -> int:
        """Get number of species in the system

        Returns:
            Number of species
        """
        return self.n_species

    def get_species_index(self, species_id: str) -> int:
        """Get index for a species

        Args:
            species_id: Species identifier

        Returns:
            Index of species in state vector

        Raises:
            KeyError: If species not found
        """
        return self.species_map[species_id]
