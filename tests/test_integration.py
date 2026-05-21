"""Integration tests for the complete SBML to Rust conversion pipeline"""

"""Integration tests for the complete SBML to Rust conversion pipeline"""

import pytest
import sympy
import tempfile
import os


import libsbml
from sbml_rust_generator import SbmlToRustConverter
from sbml_rust_generator.sbmlParser.parser import ParseSBMLFile


class TestIntegration:
    """Integration tests for the full conversion pipeline"""

    def create_simple_sbml_model(self):
        """Create a simple SBML model for testing"""
        doc = libsbml.SBMLDocument(3, 2)
        model = doc.createModel()
        model.setId("test_model")
        
        # Add compartment
        comp = model.createCompartment()
        comp.setId("comp1")
        comp.setSize(1.0)
        comp.setConstant(True)
        
        # Add species
        species1 = model.createSpecies()
        species1.setId("A")
        species1.setCompartment("comp1")
        species1.setInitialAmount(1.0)
        species1.setBoundaryCondition(False)
        species1.setHasOnlySubstanceUnits(False)
        species1.setConstant(False)
        
        species2 = model.createSpecies()
        species2.setId("B")
        species2.setCompartment("comp1")
        species2.setInitialAmount(0.0)
        species2.setBoundaryCondition(False)
        species2.setHasOnlySubstanceUnits(False)
        species2.setConstant(False)
        
        # Add parameters
        param1 = model.createParameter()
        param1.setId("k1")
        param1.setValue(0.5)
        param1.setConstant(True)
        
        param2 = model.createParameter()
        param2.setId("k2")
        param2.setValue(0.3)
        param2.setConstant(True)
        
        # Add reaction: A -> B
        reaction = model.createReaction()
        reaction.setId("R1")
        reaction.setReversible(False)
        reactant = reaction.createReactant()
        reactant.setSpecies("A")
        reactant.setStoichiometry(1.0)
        reactant.setConstant(True)
        product = reaction.createProduct()
        product.setSpecies("B")
        product.setStoichiometry(1.0)
        product.setConstant(True)
        kl = reaction.createKineticLaw()
        math_ast = libsbml.parseL3Formula("k1 * A")
        kl.setMath(math_ast)
        
        return doc

    def test_full_pipeline_simple_model(self):
        """Test the complete pipeline from SBML file to Rust code"""
        doc = self.create_simple_sbml_model()
        
        # Write to temporary file
        with tempfile.NamedTemporaryFile(mode='w', suffix='.xml', delete=False) as f:
            libsbml.writeSBMLToFile(doc, f.name)
            
            try:
                # Step 1: Parse SBML file
                model_data = ParseSBMLFile(f.name)
                
                assert "species" in model_data
                assert "parameters" in model_data
                assert "reactions" in model_data
                
                # Step 2: Convert to Rust
                converter = SbmlToRustConverter(model_data)
                rust_code = converter.convert("test_model")
                
                # Step 3: Verify Rust code contains expected elements
                assert "pub struct SimulationResult" in rust_code
                assert "pub struct SimulationConfig" in rust_code
                assert "pub fn simulate_experiment" in rust_code
                assert "A" in rust_code or "B" in rust_code  # Species names
                assert "k1" in rust_code or "k2" in rust_code  # Parameter names
                
            finally:
                os.unlink(f.name)

    def test_full_pipeline_with_assignment_rules(self):
        """Test pipeline with assignment rules"""
        doc = self.create_simple_sbml_model()
        model = doc.getModel()
        
        # Add assignment rule
        rule = model.createAssignmentRule()
        rule.setVariable("V1")
        math_ast = libsbml.parseL3Formula("k1 * 2")
        rule.setMath(math_ast)
        
        with tempfile.NamedTemporaryFile(mode='w', suffix='.xml', delete=False) as f:
            libsbml.writeSBMLToFile(doc, f.name)
            
            try:
                model_data = ParseSBMLFile(f.name)
                converter = SbmlToRustConverter(model_data)
                rust_code = converter.convert("test_model")
                
                # Should handle assignment rules
                assert rust_code is not None
                assert len(rust_code) > 0
                
            finally:
                os.unlink(f.name)

    def test_full_pipeline_with_functions(self):
        """Test pipeline with function definitions"""
        doc = self.create_simple_sbml_model()
        model = doc.getModel()
        
        # Add function definition
        func = model.createFunctionDefinition()
        func.setId("multiply")
        math_ast = libsbml.parseL3Formula("lambda(x, y, x * y)")
        func.setMath(math_ast)
        
        with tempfile.NamedTemporaryFile(mode='w', suffix='.xml', delete=False) as f:
            libsbml.writeSBMLToFile(doc, f.name)
            
            try:
                model_data = ParseSBMLFile(f.name)
                converter = SbmlToRustConverter(model_data)
                rust_code = converter.convert("test_model")
                
                # Should handle functions
                assert rust_code is not None
                
            finally:
                os.unlink(f.name)

    def test_full_pipeline_with_complex_rate_law(self):
        """Test pipeline with complex rate law expression"""
        doc = self.create_simple_sbml_model()
        model = doc.getModel()
        
        # Modify reaction to have complex rate law
        reaction = model.getReaction(0)
        kl = reaction.getKineticLaw()
        math_ast = libsbml.parseL3Formula("k1 * A / (k2 + A)")
        kl.setMath(math_ast)
        
        with tempfile.NamedTemporaryFile(mode='w', suffix='.xml', delete=False) as f:
            libsbml.writeSBMLToFile(doc, f.name)
            
            try:
                model_data = ParseSBMLFile(f.name)
                converter = SbmlToRustConverter(model_data)
                rust_code = converter.convert("test_model")
                
                # Should handle complex expressions
                assert rust_code is not None
                assert "k1" in rust_code or "k2" in rust_code
                
            finally:
                os.unlink(f.name)

