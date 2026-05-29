"""Tests for sensitivity analysis and reverse-dosimetry code generation."""

import pytest
import sympy
from sbml_rust_generator.symbolic.sensitivity_builder import SensitivityBuilder
from sbml_rust_generator.codegen.code_generator import RustBlockGenerator
from sbml_rust_generator import SbmlToRustConverter
from sbml_rust_generator.sbmlParser.parser import ParseSBMLFile


# ---------------------------------------------------------------------------
# SensitivityBuilder unit tests
# ---------------------------------------------------------------------------

class TestSensitivityBuilder:
    """Unit tests for the SensitivityBuilder symbolic module."""

    def test_simple_linear_ode(self):
        """dy/dt = -k1*A → ∂f/∂k1 = -A (sparse: 1 non-zero entry)."""
        A = sympy.Symbol("A")
        k1 = sympy.Symbol("k1")
        ode = [-k1 * A]

        sb = SensitivityBuilder(
            species_symbols={"A": A},
            species_list=["A"],
            param_order=["k1"],
        )
        elements, indices = sb.compute_parameter_sensitivities(ode)

        assert len(elements) == 1
        assert indices == [(0, 0)]
        assert elements[0] == -A

    def test_two_species_two_params(self):
        """dy0/dt = -k1*A + k2*B, dy1/dt = k1*A - k2*B."""
        A, B = sympy.symbols("A B")
        k1, k2 = sympy.symbols("k1 k2")
        ode = [-k1 * A + k2 * B, k1 * A - k2 * B]

        sb = SensitivityBuilder(
            species_symbols={"A": A, "B": B},
            species_list=["A", "B"],
            param_order=["k1", "k2"],
        )
        elements, indices = sb.compute_parameter_sensitivities(ode)

        assert len(elements) == 4
        expected_indices = {(0, 0), (0, 1), (1, 0), (1, 1)}
        assert set(indices) == expected_indices

    def test_no_parameter_dependency(self):
        """If ODE has no parameter, sensitivity is empty."""
        A = sympy.Symbol("A")
        k1 = sympy.Symbol("k1")
        ode = [-A]

        sb = SensitivityBuilder(
            species_symbols={"A": A},
            species_list=["A"],
            param_order=["k1"],
        )
        elements, indices = sb.compute_parameter_sensitivities(ode)

        assert len(elements) == 0
        assert len(indices) == 0

    def test_inline_assignment_rules(self):
        """Assignment rule V = k1 * 2 inlined into ODE."""
        A = sympy.Symbol("A")
        V = sympy.Symbol("V")
        k1 = sympy.Symbol("k1")
        ode = [-V * A]

        rules = [("V", k1 * 2)]
        inlined = SensitivityBuilder.inline_assignment_rules(ode, rules)

        assert inlined[0] == -2 * k1 * A

    def test_chained_assignment_rules(self):
        """Chained rules: V1 = k1, V2 = V1 * 2, inlined into ODE using V2."""
        A = sympy.Symbol("A")
        V2 = sympy.Symbol("V2")
        k1 = sympy.Symbol("k1")
        ode = [-V2 * A]

        rules = [("V1", k1), ("V2", sympy.Symbol("V1") * 2)]
        inlined = SensitivityBuilder.inline_assignment_rules(ode, rules)

        assert inlined[0] == -2 * k1 * A

    def test_transpose_sparse(self):
        """Transpose swaps (row, col) indices."""
        A, B = sympy.symbols("A B")
        elements = [A, B]
        indices = [(0, 1), (1, 0)]

        t_elements, t_indices = SensitivityBuilder.transpose_sparse(elements, indices)

        assert t_indices == [(1, 0), (0, 1)]
        assert t_elements == [A, B]


# ---------------------------------------------------------------------------
# Code generator sensitivity tests
# ---------------------------------------------------------------------------

class TestSensitivityCodeGeneration:
    """Tests for sensitivity-related code generation methods."""

    def setup_method(self):
        self.gen = RustBlockGenerator()

    def test_p_vector_extraction(self):
        code = self.gen.generate_p_vector_extraction(
            ["k1", "k2"],
            {"k1": 0.5, "k2": 1.0},
        )
        assert "p_values" in code
        assert '"k1"' in code
        assert '"k2"' in code
        assert "0.5f64" in code
        assert "1.0f64" in code

    def test_p_extract_inside_closure(self):
        code = self.gen.generate_p_extract_inside_closure(["k1", "k2"])
        assert "let k1 = p[0];" in code
        assert "let k2 = p[1];" in code

    def test_sensitivity_closure(self):
        A = sympy.Symbol("A")
        elements = [-A]
        indices = [(0, 0)]
        code = self.gen.generate_sensitivity_closure(elements, indices, [], 1)
        assert "sv[0]" in code
        assert "v[0]" in code

    def test_sensitivity_closure_empty(self):
        code = self.gen.generate_sensitivity_closure([], [], [], 1)
        assert "sv[i] = 0.0" in code


# ---------------------------------------------------------------------------
# Integration tests – full SBML → Rust with features
# ---------------------------------------------------------------------------

class TestSensitivityIntegration:
    """Integration tests for convert() with sensitivity and reverse_dosimetry."""

    @pytest.fixture
    def bpa_model_data(self):
        return ParseSBMLFile("data/PBPK_BPA_model_corrected.sbml")

    def test_convert_without_features_is_unchanged(self, bpa_model_data):
        converter = SbmlToRustConverter(bpa_model_data)
        code_default = converter.convert("bpa_model", wasm=False)

        converter2 = SbmlToRustConverter(bpa_model_data)
        code_no_feat = converter2.convert("bpa_model", wasm=False, features=[])

        assert code_default == code_no_feat

    def test_sensitivity_feature_generates_function(self, bpa_model_data):
        converter = SbmlToRustConverter(bpa_model_data)
        code = converter.convert("bpa", wasm=False, features=["sensitivity"])

        assert "pub fn simulate_sensitivity" in code
        assert "SensitivityConfig" in code
        assert "SensitivityResult" in code
        assert "rhs_sens_implicit" in code
        assert "solve_dense_sensitivities" in code
        assert "SensitivitiesOdeSolverMethod" in code
        assert "pub fn simulate_experiment" in code

    def test_reverse_dosimetry_feature_generates_function(self, bpa_model_data):
        converter = SbmlToRustConverter(bpa_model_data)
        code = converter.convert("bpa", wasm=False, features=["reverse_dosimetry"])

        assert "pub fn reverse_dosimetry" in code
        assert "ReverseDosimetryConfig" in code
        assert "ReverseDosimetryResult" in code
        assert "dose_parameters" in code
        assert "optimal_parameters" in code
        assert "observed_data" in code
        assert "gradient" in code

    def test_both_features_together(self, bpa_model_data):
        converter = SbmlToRustConverter(bpa_model_data)
        code = converter.convert(
            "bpa", wasm=True,
            features=["sensitivity", "reverse_dosimetry"]
        )

        assert "pub fn simulate_experiment" in code
        assert "pub fn simulate_sensitivity" in code
        assert "pub fn reverse_dosimetry" in code
        assert "#[wasm_bindgen]" in code

    def test_sensitivity_p_vector_present(self, bpa_model_data):
        converter = SbmlToRustConverter(bpa_model_data)
        code = converter.convert("bpa", wasm=False, features=["sensitivity"])

        assert "let p_values: Vec<f64>" in code
        assert ".p(p_values" in code

    def test_euromix_sensitivity(self):
        model_data = ParseSBMLFile("data/euromix.sbml")
        converter = SbmlToRustConverter(model_data)
        code = converter.convert(
            "euromix", wasm=True,
            features=["sensitivity", "reverse_dosimetry"]
        )

        assert "pub fn simulate_sensitivity" in code
        assert "pub fn reverse_dosimetry" in code
        assert len(code) > 50000
