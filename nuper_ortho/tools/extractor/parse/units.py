import re
from typing import Any, Dict, Optional, Tuple

_UREG: Optional[Any] = None

DXF_INSUNITS_MAP: Dict[int, str] = {
    1: "inch",
    2: "foot",
    4: "millimeter",
    5: "centimeter",
    6: "meter",
    13: "micrometer",
}

_UNIT_ALIASES: Dict[str, str] = {
    '"': "inch",
    "in": "inch",
    "inch": "inch",
    "inches": "inch",
    "ft": "foot",
    "foot": "foot",
    "feet": "foot",
    "mil": "thou",
    "thou": "thou",
    "µm": "micrometer",
    "μm": "micrometer",
    "um": "micrometer",
    "micron": "micrometer",
    "microns": "micrometer",
    "micrometer": "micrometer",
    "micrometers": "micrometer",
    "mm": "millimeter",
    "millimeter": "millimeter",
    "millimeters": "millimeter",
    "cm": "centimeter",
    "centimeter": "centimeter",
    "centimeters": "centimeter",
    "m": "meter",
    "meter": "meter",
    "meters": "meter",
    "°": "degree",
    "deg": "degree",
    "degree": "degree",
    "degrees": "degree",
    "rad": "radian",
    "radian": "radian",
    "radians": "radian",
}

_ANGLE_UNITS = {"degree", "radian"}
_VALUE_UNIT_RE = re.compile(
    r'^\s*([+-]?\d+(?:[.,]\d+)?)\s*("|µm|μm|um|microns?|millimeters?|centimeters?|meters?|mm|cm|m|inches?|inch|in|mil|thou|ft|feet|foot|°|deg|degrees?|rad|radians?)?\s*$',
    re.IGNORECASE,
)


def get_unit_registry() -> Any:
    """Lazily initialize and return the singleton pint UnitRegistry."""
    global _UREG
    if _UREG is None:
        import pint

        _UREG = pint.UnitRegistry()
    return _UREG


def _normalize_unit_alias(unit: str) -> str:
    raw = (unit or "").strip()
    if not raw:
        raise ValueError("Empty unit string")
    if raw in _UNIT_ALIASES:
        return _UNIT_ALIASES[raw]
    lowered = raw.lower()
    if lowered in _UNIT_ALIASES:
        return _UNIT_ALIASES[lowered]
    return lowered


def convert_length(value: float, from_unit: str, to_unit: str = "mm") -> float:
    """Convert a length value using pint and reject incompatible dimensions."""
    ureg = get_unit_registry()
    src = _normalize_unit_alias(from_unit)
    dst = _normalize_unit_alias(to_unit)
    try:
        qty = ureg.Quantity(float(value), src)
        if not qty.check("[length]"):
            raise ValueError(f"Source unit '{from_unit}' is not a length unit")
        converted = qty.to(dst)
        if not converted.check("[length]"):
            raise ValueError(f"Target unit '{to_unit}' is not a length unit")
        return float(converted.magnitude)
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError(f"Incompatible length conversion '{from_unit}' -> '{to_unit}': {exc}") from exc


def convert_angle(value: float, from_unit: str, to_unit: str = "degree") -> float:
    """Convert an angular value using pint and reject non-angle units."""
    ureg = get_unit_registry()
    src = _normalize_unit_alias(from_unit)
    dst = _normalize_unit_alias(to_unit)
    if src not in _ANGLE_UNITS or dst not in _ANGLE_UNITS:
        try:
            qty = ureg.Quantity(float(value), src)
            target_qty = ureg.Quantity(1.0, dst)
            if qty.dimensionality != target_qty.dimensionality:
                raise ValueError(f"Incompatible angle units '{from_unit}' -> '{to_unit}'")
        except Exception as exc:
            raise ValueError(f"Invalid angle unit conversion '{from_unit}' -> '{to_unit}': {exc}") from exc
    try:
        return float(ureg.Quantity(float(value), src).to(dst).magnitude)
    except Exception as exc:
        raise ValueError(f"Incompatible angle conversion '{from_unit}' -> '{to_unit}': {exc}") from exc


def normalize_dimension_to_mm(
    nominal: float,
    upper_tol: float = 0.0,
    lower_tol: float = 0.0,
    unit: str = "mm",
) -> Dict[str, Any]:
    """Normalize nominal and bilateral tolerances into millimeters."""
    canonical = _normalize_unit_alias(unit)
    nom_mm = convert_length(nominal, canonical, "millimeter")
    up_mm = convert_length(upper_tol, canonical, "millimeter")
    low_mm = convert_length(lower_tol, canonical, "millimeter")
    return {
        "nominal_mm": round(nom_mm, 6),
        "upper_tol_mm": round(up_mm, 6),
        "lower_tol_mm": round(low_mm, 6),
        "source_unit": canonical,
        "converted": canonical != "millimeter",
    }


def parse_value_with_unit(text: str, default_unit: str = "mm") -> Tuple[float, str]:
    """Parse numeric value + unit string and return magnitude in mm (length) or degree (angle)."""
    match = _VALUE_UNIT_RE.match(text or "")
    if not match:
        raise ValueError(f"Cannot parse value with unit from '{text}'")
    raw_num = match.group(1).replace(",", ".")
    raw_unit = match.group(2) or default_unit
    val = float(raw_num)
    canonical = _normalize_unit_alias(raw_unit)
    if canonical in _ANGLE_UNITS:
        return (round(convert_angle(val, canonical, "degree"), 6), canonical)
    return (round(convert_length(val, canonical, "millimeter"), 6), canonical)
