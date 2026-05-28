# File: sbml_rust_generator/codegen/template_manager.py
"""Manages Rust code templates and file assembly"""

from typing import Dict, List, Tuple


class RustTemplateManager:
    """Manages Rust code templates and assembles complete files"""

    def __init__(self):
        """Initialize template manager"""
        pass

    def generate_struct_fields(
        self,
        species_list: List[str],
        params: Dict[str, float],
        compartments: Dict[str, float],
        species_initial_amounts: Dict[str, float] = None,
    ) -> Tuple[str, str]:
        """Generate struct field definitions for the result struct.

        Parameters are no longer mapped to typed struct fields; they are
        looked up at runtime from ``config.parameters`` (a HashMap).
        ``param_fields`` is intentionally returned empty for compatibility with
        existing callers, while the ``species_fields`` block defines the
        ``SimulationResult.species`` HashMap.
        """
        species_fields = "    pub species: std::collections::HashMap<String, Vec<f64>>,"
        return species_fields, ""

    def assemble_rust_file(
        self, model_name: str, components: Dict[str, str], wasm: bool = True
    ) -> str:
        """Assemble complete Rust file from components.

        The generated module exposes ``simulate_experiment(config_json)`` plus
        metadata helpers. ``config_json`` matches the schema consumed by the
        React boilerplate UI (``start_time``, ``end_time``, ``num_points``,
        ``parameters`` map, ``events``, ``periodic_events``).
        """
        species_index_entries = self._build_species_index_entries(components)
        return self._render_module(model_name, components, species_index_entries, wasm)

    def _reindent(self, block: str, target_leading_spaces: int) -> str:
        """Re-indent a generated block to a given absolute leading-space depth.

        The first non-empty line is rebased to ``target_leading_spaces`` and the
        relative indentation of the remaining lines is preserved.
        """
        if not block:
            return block
        lines = block.splitlines(keepends=True)
        base_indent: int | None = None
        for line in lines:
            stripped = line.lstrip(" ")
            if not stripped.strip():
                continue
            base_indent = len(line) - len(stripped)
            break
        if base_indent is None:
            return block
        delta = target_leading_spaces - base_indent
        if delta == 0:
            return block
        rebased: List[str] = []
        for line in lines:
            if not line.strip():
                rebased.append(line)
                continue
            if delta > 0:
                rebased.append(" " * delta + line)
            else:
                strip_n = min(-delta, len(line) - len(line.lstrip(" ")))
                rebased.append(line[strip_n:])
        return "".join(rebased)

    def _build_species_index_entries(self, components: Dict[str, str]) -> str:
        """Build runtime ``HashMap<&str, usize>`` entries for species lookups."""
        species_map: Dict[str, int] = components.get("species_index_map", {})
        if not species_map:
            return ""
        return ",\n".join(
            f'        ("{s_id}", {idx})' for s_id, idx in species_map.items()
        )

    def _render_module(
        self,
        model_name: str,
        components: Dict[str, str],
        species_index_entries: str,
        wasm: bool,
    ) -> str:
        parts: List[str] = []

        if wasm:
            parts.append(
                f"// Generated WASM-compatible Rust code from SBML model: {model_name}\n"
            )
        else:
            parts.append(
                f"// Generated native Rust code from SBML model: {model_name}\n"
            )
        parts.append("// Uses SymPy CSE for optimized derivatives and Jacobian\n")
        # Some models expand large serde_json::json! macros for metadata; raise
        # the recursion limit so the macro expansion always succeeds.
        parts.append("#![recursion_limit = \"1024\"]\n\n")

        parts.append(
            "use diffsol::{OdeBuilder, OdeSolverMethod, OdeSolverStopReason, Vector};\n"
        )
        if wasm:
            parts.append("use wasm_bindgen::prelude::*;\n")
        parts.append("use serde::{Deserialize, Serialize};\n")
        parts.append("use std::collections::HashMap;\n\n")

        parts.append("type M = diffsol::NalgebraMat<f64>;\n")
        parts.append("type LS = diffsol::NalgebraLU<f64>;\n\n")

        parts.append(self._render_structs(components))

        if wasm:
            parts.append("#[wasm_bindgen]\n")
            parts.append('extern "C" {\n')
            parts.append("    #[wasm_bindgen(js_namespace = console)]\n")
            parts.append("    fn log(s: &str);\n")
            parts.append("}\n\n")
            parts.append("macro_rules! console_log {\n")
            parts.append(
                "    ($($t:tt)*) => (log(&format_args!($($t)*).to_string()))\n"
            )
            parts.append("}\n\n")
        else:
            parts.append("macro_rules! console_log {\n")
            parts.append(
                "    ($($t:tt)*) => (println!($($t)*))\n"
            )
            parts.append("}\n\n")

        parts.append(self._render_helpers())

        if wasm:
            parts.append("#[wasm_bindgen]\n")
        parts.append("pub fn simulate_experiment(config_json: &str) -> String {\n")

        if wasm:
            parts.append('    console_log!("Starting simulation...");\n\n')
        else:
            parts.append('    println!("Starting simulation...");\n\n')

        parts.append(
            "    let config: SimulationConfig = match serde_json::from_str(config_json) {\n"
        )
        parts.append("        Ok(c) => c,\n")
        parts.append("        Err(e) => {\n")
        parts.append(
            '            return error_result(&format!("Error parsing config: {}", e));\n'
        )
        parts.append("        }\n")
        parts.append("    };\n\n")

        parts.append("    if config.num_points < 2 {\n")
        parts.append(
            '        return error_result("num_points must be >= 2");\n'
        )
        parts.append("    }\n")
        parts.append("    if !(config.end_time > config.start_time) {\n")
        parts.append(
            '        return error_result("end_time must be greater than start_time");\n'
        )
        parts.append("    }\n\n")

        parts.append(components["param_extract"])
        parts.append("\n")
        # Initial assignments MUST emit before assignment rules: SBML
        # assignment rules frequently consume values that are themselves
        # computed by an initialAssignment (e.g. CO, VUrineC, VmaxLMet1c).
        parts.append(components.get("initial_assignments", ""))
        parts.append("\n\n")
        parts.append(components.get("assignment_rules", ""))
        parts.append("\n\n")
        parts.append(components.get("root_fn", ""))

        parts.append("    // RHS Closure\n")
        parts.append(
            "    let rhs = |y: &diffsol::NalgebraVec<f64>, _p: &diffsol::NalgebraVec<f64>, t: f64, dy: &mut diffsol::NalgebraVec<f64>| {\n"
        )
        parts.append("        // Map species names to y indices\n")
        parts.append(components["species_extract"])
        parts.append("\n\n")
        parts.append("        // Temporary variables (CSE)\n")
        parts.append(components["temp_vars"])
        parts.append("\n\n")
        parts.append("        // Derivatives\n")
        parts.append(components["rhs_block"])
        parts.append("\n")
        parts.append("    };\n\n")

        parts.append("    // Jacobian Closure (Matrix-Vector Product)\n")
        parts.append(
            "    let jac = |y: &diffsol::NalgebraVec<f64>, _p: &diffsol::NalgebraVec<f64>, t: f64, v: &diffsol::NalgebraVec<f64>, jv: &mut diffsol::NalgebraVec<f64>| {\n"
        )
        parts.append("        for i in 0..jv.len() { jv[i] = 0.0; }\n\n")
        parts.append("        // Map species names to y indices\n")
        parts.append(components["species_extract"])
        parts.append("\n\n")
        parts.append("        // Temporary variables (CSE)\n")
        parts.append(components["temp_vars"])
        parts.append("\n\n")
        parts.append("        // Jacobian-Vector Product\n")
        parts.append(components["jac_block"])
        parts.append("\n")
        parts.append("    };\n\n")

        init_block = components.get("init_block", "")
        if init_block:
            parts.append(init_block)
        else:
            parts.append(
                "    let init = |_y0: &diffsol::NalgebraVec<f64>, _t: f64, y: &mut diffsol::NalgebraVec<f64>| {\n"
            )
            parts.append(
                f"        for i in 0..{components['n_species']} {{ y[i] = 0.0; }}\n"
            )
            parts.append("    };\n\n")

        parts.append("    let problem = OdeBuilder::<M>::new()\n")
        parts.append("        .t0(config.start_time)\n")
        parts.append("        .rhs_implicit(rhs, jac)\n")
        parts.append(f"        .init(init, {components['n_species']})\n")
        root_reg = components.get("root_registration", "")
        if root_reg:
            parts.append("        ")
            parts.append(root_reg)
            parts.append("\n")
        parts.append("        .build()\n")
        parts.append("        .unwrap();\n\n")

        parts.append("    let mut solver = problem.bdf::<LS>().unwrap();\n")
        parts.append("    let mut time: Vec<f64> = Vec::with_capacity(config.num_points);\n\n")

        parts.append("    // Result vectors per species\n")
        parts.append(components["result_vectors_init"])
        parts.append("\n\n")

        parts.append("    // Record initial state at t = start_time\n")
        parts.append(components["initial_pushes"])
        parts.append("\n")
        parts.append("    time.push(config.start_time);\n\n")

        parts.append("    // Species-name to y-index map for runtime event lookups\n")
        parts.append("    let species_index: HashMap<&'static str, usize> = HashMap::from([\n")
        if species_index_entries:
            parts.append(species_index_entries)
            parts.append("\n")
        parts.append("    ]);\n\n")

        parts.append("    // Build sorted timeline of sample points and external events\n")
        parts.append(
            "    let mut timeline: Vec<TimelineEntry> = Vec::new();\n"
        )
        parts.append(
            "    let dt = (config.end_time - config.start_time) / (config.num_points as f64 - 1.0);\n"
        )
        parts.append("    for i in 1..config.num_points {\n")
        parts.append(
            "        let t_sample = config.start_time + (i as f64) * dt;\n"
        )
        parts.append(
            "        let t_sample = if i + 1 == config.num_points { config.end_time } else { t_sample };\n"
        )
        parts.append(
            "        timeline.push(TimelineEntry { t: t_sample, kind: TimelineKind::Sample });\n"
        )
        parts.append("    }\n\n")

        parts.append("    for ev in &config.events {\n")
        parts.append(
            "        if ev.time < config.start_time - 1e-12 || ev.time > config.end_time + 1e-12 {\n"
        )
        parts.append("            continue;\n")
        parts.append("        }\n")
        parts.append(
            "        timeline.push(TimelineEntry { t: ev.time, kind: TimelineKind::Event(EventAction { target: ev.target.clone(), kind: parse_event_kind(&ev.event_type), value: ev.value }) });\n"
        )
        parts.append("    }\n\n")

        parts.append("    for pev in &config.periodic_events {\n")
        parts.append("        let mut t = pev.start_time;\n")
        parts.append("        let mut count: u64 = 0;\n")
        parts.append("        while t <= config.end_time + 1e-12 {\n")
        parts.append("            if let Some(max_reps) = pev.repetitions {\n")
        parts.append("                if count >= max_reps as u64 { break; }\n")
        parts.append("            }\n")
        parts.append(
            "            if t >= config.start_time - 1e-12 {\n"
        )
        parts.append(
            "                timeline.push(TimelineEntry { t, kind: TimelineKind::Event(EventAction { target: pev.target.clone(), kind: parse_event_kind(&pev.event_type), value: pev.value }) });\n"
        )
        parts.append("            }\n")
        parts.append("            t += pev.period;\n")
        parts.append("            count += 1;\n")
        parts.append("            if pev.period <= 0.0 { break; }\n")
        parts.append("        }\n")
        parts.append("    }\n\n")

        parts.append(
            "    timeline.sort_by(|a, b| match a.t.partial_cmp(&b.t).unwrap_or(std::cmp::Ordering::Equal) {\n"
        )
        parts.append(
            "        std::cmp::Ordering::Equal => timeline_kind_order(&a.kind).cmp(&timeline_kind_order(&b.kind)),\n"
        )
        parts.append("        other => other,\n")
        parts.append("    });\n\n")

        parts.append("    for entry in timeline {\n")
        parts.append(
            "        let target_t = entry.t.min(config.end_time);\n"
        )
        parts.append(
            "        if target_t > solver.state().t + 1e-12 {\n"
        )
        parts.append("            solver.set_stop_time(target_t).unwrap();\n")
        parts.append("            loop {\n")
        parts.append("                match solver.step() {\n")
        parts.append(
            "                    Ok(OdeSolverStopReason::InternalTimestep) => continue,\n"
        )
        parts.append(
            "                    Ok(OdeSolverStopReason::TstopReached) => break,\n"
        )
        event_handling = components.get("event_handling", "")
        if event_handling:
            parts.append(self._reindent(event_handling, 20))
        else:
            parts.append(
                "                    Ok(OdeSolverStopReason::RootFound(_)) => break,\n"
            )
        parts.append(
            '                    Err(_) => return error_result("Solver Error"),\n'
        )
        parts.append("                }\n")
        parts.append("            }\n")
        parts.append("        }\n")
        parts.append("        match entry.kind {\n")
        parts.append("            TimelineKind::Sample => {\n")
        parts.append(components["loop_pushes"])
        parts.append("\n")
        parts.append("                time.push(solver.state().t);\n")
        parts.append("            }\n")
        parts.append("            TimelineKind::Event(action) => {\n")
        parts.append(
            "                if let Some(idx) = species_index.get(action.target.as_str()) {\n"
        )
        parts.append(
            "                    let current = solver.state().y[*idx];\n"
        )
        parts.append(
            "                    let new_value = match action.kind { EventKind::Set => action.value, EventKind::Add => current + action.value };\n"
        )
        parts.append(
            "                    solver.state_mut().y[*idx] = new_value;\n"
        )
        parts.append("                } else {\n")
        parts.append(
            '                    console_log!("Skipping event for non-species target: {}", action.target);\n'
        )
        parts.append("                }\n")
        parts.append("            }\n")
        parts.append("        }\n")
        parts.append("    }\n\n")

        parts.append("    let mut species_map: HashMap<String, Vec<f64>> = HashMap::new();\n")
        parts.append(components["map_inserts"])
        parts.append("\n\n")

        parts.append("    let result = SimulationResult {\n")
        parts.append("        time,\n")
        parts.append("        species: species_map,\n")
        parts.append("        error: None,\n")
        parts.append("    };\n")
        parts.append("    serde_json::to_string(&result).unwrap()\n")
        parts.append("}\n\n")

        metadata_functions = components.get("metadata_functions", "")
        if metadata_functions:
            parts.append(metadata_functions)

        return "".join(parts)

    def _render_structs(self, components: Dict[str, str]) -> str:
        """Render the JSON-serializable structs used by ``simulate_experiment``."""
        species_fields = components["species_fields"]
        return (
            "#[derive(Serialize, Deserialize)]\n"
            "pub struct SimulationResult {\n"
            f"{species_fields}\n"
            "    pub time: Vec<f64>,\n"
            "    #[serde(skip_serializing_if = \"Option::is_none\")]\n"
            "    pub error: Option<String>,\n"
            "}\n\n"
            "#[derive(Deserialize)]\n"
            "pub struct SimulationEventConfig {\n"
            "    pub time: f64,\n"
            "    pub target: String,\n"
            "    #[serde(rename = \"type\")]\n"
            "    pub event_type: String,\n"
            "    pub value: f64,\n"
            "}\n\n"
            "#[derive(Deserialize)]\n"
            "pub struct PeriodicEventConfig {\n"
            "    pub start_time: f64,\n"
            "    pub period: f64,\n"
            "    #[serde(default)]\n"
            "    pub repetitions: Option<u64>,\n"
            "    pub target: String,\n"
            "    #[serde(rename = \"type\")]\n"
            "    pub event_type: String,\n"
            "    pub value: f64,\n"
            "}\n\n"
            "#[derive(Deserialize)]\n"
            "pub struct SimulationConfig {\n"
            "    pub start_time: f64,\n"
            "    pub end_time: f64,\n"
            "    pub num_points: usize,\n"
            "    #[serde(default)]\n"
            "    pub parameters: HashMap<String, f64>,\n"
            "    #[serde(default)]\n"
            "    pub events: Vec<SimulationEventConfig>,\n"
            "    #[serde(default)]\n"
            "    pub periodic_events: Vec<PeriodicEventConfig>,\n"
            "}\n\n"
        )

    def _render_helpers(self) -> str:
        """Render shared event/timeline helper enums and functions."""
        return (
            "#[derive(Clone, Copy)]\n"
            "enum EventKind { Set, Add }\n\n"
            "fn parse_event_kind(value: &str) -> EventKind {\n"
            "    if value.eq_ignore_ascii_case(\"add\") { EventKind::Add } else { EventKind::Set }\n"
            "}\n\n"
            "struct EventAction {\n"
            "    target: String,\n"
            "    kind: EventKind,\n"
            "    value: f64,\n"
            "}\n\n"
            "enum TimelineKind {\n"
            "    Sample,\n"
            "    Event(EventAction),\n"
            "}\n\n"
            "struct TimelineEntry {\n"
            "    t: f64,\n"
            "    kind: TimelineKind,\n"
            "}\n\n"
            "fn timeline_kind_order(kind: &TimelineKind) -> u8 {\n"
            "    match kind {\n"
            "        TimelineKind::Event(_) => 0,\n"
            "        TimelineKind::Sample => 1,\n"
            "    }\n"
            "}\n\n"
            "fn error_result(message: &str) -> String {\n"
            "    let result = SimulationResult {\n"
            "        species: HashMap::new(),\n"
            "        time: Vec::new(),\n"
            "        error: Some(message.to_string()),\n"
            "    };\n"
            "    serde_json::to_string(&result).unwrap()\n"
            "}\n\n"
        )

    def create_minimal_template(self, model_name: str) -> str:
        """Create a minimal Rust template for testing

        Args:
            model_name: Name of the model

        Returns:
            Minimal Rust code template
        """
        return f"""// Minimal SBML model: {model_name}

pub fn hello() {{
    println!("Hello from {model_name}!");
}}
"""
