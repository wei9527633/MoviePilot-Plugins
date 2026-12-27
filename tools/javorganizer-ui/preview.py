"""Share the plugin's naming rules at build time. No server-supplied JS is evaluated."""
import ast
from pathlib import Path

module = ast.parse(Path("../../plugins.v3/javorganizer/__init__.py").read_text())
function = next(n for n in ast.walk(module) if isinstance(n, ast.FunctionDef) and n.name == "_naming_preview_expr")
expr = next(n.value for n in function.body if isinstance(n, ast.Assign) and n.targets[0].id == "js")
assert len(expr.values) == 3 and isinstance(expr.values[1], ast.FormattedValue)
print("(model, sample) => " + expr.values[0].value + "sample" + expr.values[2].value)
