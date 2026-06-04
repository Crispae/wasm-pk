"""Tests for generalized rate-rule, time-dependent assignment-rule, and
boundary-species handling in the SBML to Rust converter."""

from pathlib import Path

import pytest
import sympy

from sbml_rust_generator import SbmlToRustConverter
from sbml_rust_generator.sbmlParser.parser import ParseSBMLFile

PROJECT_ROOT = Path(__file__).resolve().parents[1]
FLUTAMIDE = PROJECT_ROOT / "SBMLs" / "flutamide.xml"
TYLUTKI = PROJECT_ROOT / "data" / "Tylutki2017.xml"


def build_model_data(
    species=None,
    parameters=None,
    compartments=None,
    reactions=None,
    assignment_rules=None,
    rate_rules=None,
    initial_assignments=None,
):
    """Assemble a minimal model_data dict accepted by SbmlToRustConverter."""
    return {
        "species": species or {},
        "parameters": parameters or {},
        "compartments": compartments or {},
        "reactions": reactions or {},
        "functions": {},
        "assignmentRules": assignment_rules or {},
        "rateRules": rate_rules or {},
        "initialAssignments": initial_assignments or {},
        "events": {},
    }


class TestStateVariableComputation:
    """The integrator state vector must be derived generically."""

    def test_species_promotion_and_exclusion(self):
        model_data = build_model_data(
            species={
                "A": {"value": 0.0, "compartment": "c", "isBoundarySpecies": False},
                "B": {"value": 0.0, "compartment": "c", "isBoundarySpecies": True},
                "C": {"value": 0.0, "compartment": "c", "isBoundarySpecies": False},
            },
            parameters={
                "P": {"value": 0.0, "constant": False},
                "k": {"value": 1.0, "constant": True},
            },
            compartments={"c": {"size": 1.0}},
            assignment_rules={"ar": {"variable": "C", "math": "k"}},
            rate_rules={
                "rrA": {"variable": "A", "math": "k * A"},
                "rrP": {"variable": "P", "math": "k"},
            },
        )
        converter = SbmlToRustConverter(model_data)

        # A: normal species -> state. B: boundary, no rate rule -> excluded.
        # C: assignment-rule target -> excluded. P: parameter w/ rate rule ->
        # promoted to state (after species, preserving order).
        assert converter.state_list == ["A", "P"]
        assert converter.state_map == {"A": 0, "P": 1}

    def test_boundary_species_with_rate_rule_is_state(self):
        model_data = build_model_data(
            species={
                "A": {"value": 0.0, "compartment": "c", "isBoundarySpecies": True},
            },
            parameters={"k": {"value": 1.0, "constant": True}},
            compartments={"c": {"size": 1.0}},
            rate_rules={"rrA": {"variable": "A", "math": "k"}},
        )
        converter = SbmlToRustConverter(model_data)
        assert converter.state_list == ["A"]


class TestTimeDependentAssignmentRules:
    """Assignment rules that depend on time must be inlined, not hoisted."""

    def test_time_rule_is_classified_dynamic(self):
        model_data = build_model_data(
            species={"A": {"value": 0.0, "compartment": "c"}},
            parameters={
                "koa": {"value": 2.0, "constant": True},
                "tstart": {"value": 0.0, "constant": True},
                "anaus": {"value": 0.0, "constant": False},
                "Input": {"value": 0.0, "constant": False},
            },
            compartments={"c": {"size": 1.0}},
            assignment_rules={
                "a1": {"variable": "anaus", "math": "tanh(t - tstart)"},
                "a2": {"variable": "Input", "math": "koa * anaus"},
            },
            rate_rules={"rrA": {"variable": "A", "math": "Input"}},
        )
        converter = SbmlToRustConverter(model_data)
        rules = converter.assignment_processor.process(model_data)
        static_rules, dynamic_subs = converter._split_assignment_rules(rules)

        # Neither rule may be hoisted to outer scope.
        assert static_rules == []
        # The time-dependent rule and the rule that depends on it are inlined.
        assert sympy.Symbol("anaus") in dynamic_subs
        assert sympy.Symbol("Input") in dynamic_subs

    def test_time_dosing_lands_inside_rhs_closure(self):
        model_data = build_model_data(
            species={"A": {"value": 0.0, "compartment": "c"}},
            parameters={
                "koa": {"value": 2.0, "constant": True},
                "tstart": {"value": 0.0, "constant": True},
                "anaus": {"value": 0.0, "constant": False},
                "Input": {"value": 0.0, "constant": False},
            },
            compartments={"c": {"size": 1.0}},
            assignment_rules={
                "a1": {"variable": "anaus", "math": "tanh(t - tstart)"},
                "a2": {"variable": "Input", "math": "koa * anaus"},
            },
            rate_rules={"rrA": {"variable": "A", "math": "Input"}},
        )
        converter = SbmlToRustConverter(model_data)
        rust = converter.convert("time_model", wasm=False)

        rhs_pos = rust.index("let rhs =")
        # The time-dependent dosing math (tanh) must only appear inside the
        # RHS/Jacobian closures, where `t` is in scope.
        assert "tanh" not in rust[:rhs_pos]
        assert "tanh" in rust[rhs_pos:]

        stats = converter.get_ode_stats()
        assert stats["nonzero_rhs"] >= 1
        assert stats["nonzero_jac"] >= 0  # may be 0 if RHS doesn't depend on A


class TestRateRuleOnlyModel:
    """A rate-rule-only model must produce real dynamics."""

    def test_rate_rule_only_nonzero_dynamics(self):
        model_data = build_model_data(
            species={
                "A": {"value": 1.0, "compartment": "c"},
                "B": {"value": 0.0, "compartment": "c"},
            },
            parameters={"k": {"value": 0.5, "constant": True}},
            compartments={"c": {"size": 1.0}},
            rate_rules={
                "rrA": {"variable": "A", "math": "-k * A"},
                "rrB": {"variable": "B", "math": "k * A"},
            },
        )
        converter = SbmlToRustConverter(model_data)
        converter.convert("rr_only", wasm=False)
        stats = converter.get_ode_stats()

        assert stats["n_state"] == 2
        assert stats["nonzero_rhs"] == 2
        assert stats["nonzero_jac"] >= 1


class TestRealModels:
    """End-to-end conversion of real rate-rule models from the corpus."""

    @pytest.mark.skipif(not FLUTAMIDE.is_file(), reason="flutamide.xml not present")
    def test_flutamide_compiles_with_dynamics(self):
        model_data = ParseSBMLFile(str(FLUTAMIDE))
        converter = SbmlToRustConverter(model_data)
        rust = converter.convert("flutamide", wasm=True)

        stats = converter.get_ode_stats()
        # 12 species, all rate-rule driven -> every state has a non-zero RHS.
        assert stats["n_state"] == 12
        assert stats["nonzero_rhs"] == 12
        assert stats["nonzero_jac"] >= 1

        # The time-dependent dosing must be inlined into the RHS closure; no
        # bare `t` reference may appear at outer scope (this was the CI bug).
        rhs_pos = rust.index("let rhs =")
        assert "tanh" not in rust[:rhs_pos]
        assert "tanh" in rust[rhs_pos:]

    @pytest.mark.skipif(not TYLUTKI.is_file(), reason="Tylutki2017.xml not present")
    def test_tylutki_rate_rules_wired(self):
        model_data = ParseSBMLFile(str(TYLUTKI))
        converter = SbmlToRustConverter(model_data)
        converter.convert("tylutki", wasm=True)

        stats = converter.get_ode_stats()
        # Rate-rule-only model: must have real (non-zero) dynamics.
        assert stats["nonzero_rhs"] > 0
        assert stats["nonzero_jac"] > 0
