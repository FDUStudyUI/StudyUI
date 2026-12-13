"""Shared option vocabularies for node forms.

Values are the literal strings written into node config, so they stay stable
for flows and validation; the display label is the same token because these are
scientific units and identifiers. Forms render them as searchable dropdowns and
still accept a custom value where the vocabulary cannot be exhaustive.
"""

from __future__ import annotations

ANGLE_UNITS = ["deg", "2theta", "rad"]
WAVENUMBER_UNITS = ["cm^-1", "nm", "um", "eV", "THz"]
INTENSITY_UNITS = ["unspecified", "counts", "cps", "a.u.", "absorbance", "%T", "mV"]
LENGTH_UNITS = ["px", "nm", "um", "mm", "cm", "m"]
THERMAL_X_UNITS = ["degC", "K", "s", "min"]
THERMAL_Y_UNITS = ["%", "mg", "g", "W/g", "mW/mg", "mW/g", "W", "mW"]
TIME_UNITS = ["s", "min", "h", "ms"]
MASS_UNITS = ["mg", "g", "kg"]
CONCENTRATION_UNITS = ["mol/L", "mmol/L", "umol/L", "ppm", "ppb", "wt%", "at%"]
ENERGY_UNITS = ["eV", "keV", "J", "kJ/mol"]
VOLTAGE_UNITS = ["V", "mV", "uV"]
CURRENT_UNITS = ["A", "mA", "uA"]
PRESSURE_UNITS = ["Pa", "kPa", "MPa", "GPa", "bar", "atm"]
CAPACITY_UNITS = ["mAh/g", "mAh", "Ah", "C"]
GENERIC_UNITS = ["unspecified", *WAVENUMBER_UNITS, *LENGTH_UNITS, *TIME_UNITS, *MASS_UNITS]

# Filter operators understood by preprocess.filter.
FILTER_OPERATORS = [
    "eq",
    "ne",
    "lt",
    "le",
    "gt",
    "ge",
    "in",
    "not_in",
    "contains",
    "isna",
    "notna",
]

DELIMITERS = ["auto", ",", ";", "|", "\t", " "]
