"""Scientific runtime guard evaluation for material protocol forms."""

from materials_quality.science.runtime_guards import evaluate_runtime_guards


def evaluate_spec_guards(table, spec):
    """Evaluate runtime GUARD checks for a protocol spec, matching material_protocols.py."""
    task = spec["task"]
    x, y = spec.get("x"), spec.get("y")
    if not x or not y or x not in table.columns or y not in table.columns:
        return None
    guard_table = table.sort_values(x, kind="stable") if spec.get("sort", False) else table
    guard_cfg = {
        "strain_col": x,
        "stress_col": y,
        "x_col": x,
        "y_col": y,
        "sort": bool(spec.get("sort", False)),
    }
    if task == "mechanics":
        if "fit_range" in spec:
            guard_cfg["fit_range"] = spec["fit_range"]
    elif task == "spectra":
        guard_cfg["mode"] = spec.get("signal_kind", "absorbance")
    elif task == "xrd":
        guard_cfg.update(has_reference_pattern=False, claims_phase_id=False)
    elif task == "battery":
        guard_cfg.update(
            cycle_col=x,
            c_rate_col=spec.get("c_rate_col"),
            requested_metric=spec.get("requested_metric", "retention"),
        )
    elif task == "thermal":
        guard_cfg.update(
            temp_col=x,
            signal_col=y,
            heating_rate=spec.get("heating_rate"),
            atmosphere=spec.get("atmosphere"),
        )
    return evaluate_runtime_guards(task, guard_table, config=guard_cfg).to_dict()
