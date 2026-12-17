"""Full YAML validation through PyYAML's safe loader, when PyYAML is installed (it is not a dependency)."""

from __future__ import annotations


def safe_parse(content: str) -> tuple[bool, str | None]:
    """(available, error). available is False when PyYAML is not installed."""
    try:
        import yaml
    except ImportError:
        return False, None
    try:
        list(yaml.safe_load_all(content))
    except yaml.YAMLError as exc:
        return True, f"not valid YAML: {exc}"
    return True, None
