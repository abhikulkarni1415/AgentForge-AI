"""Optional integrations (M5). The core runtime is standard library only; modules in this package may import a
third-party package, always inside a function and guarded by ImportError, so the core works without it.

- `yamlcheck`: full YAML validation with PyYAML's safe loader, when PyYAML happens to be installed.
- `office`: DOCX/XLSX/PPTX/PDF from a JSON spec (the `[office]` extra: python-docx, openpyxl, python-pptx,
  reportlab).
"""
