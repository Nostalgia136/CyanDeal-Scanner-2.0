import ast
import unittest
from pathlib import Path


class TkinterRegressionTests(unittest.TestCase):
    def test_tk_buttons_do_not_use_unsupported_active_constructor_option(self):
        source_path = Path(__file__).resolve().parents[1] / "desktop_app.py"
        tree = ast.parse(source_path.read_text(encoding="utf-8"), filename=str(source_path))
        offenders = []
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            if isinstance(func, ast.Attribute) and func.attr == "Button":
                if any(keyword.arg == "active" for keyword in node.keywords):
                    offenders.append(node.lineno)
        self.assertEqual(
            offenders,
            [],
            "tk.Button does not accept active=; use supported state/activeforeground/"
            "activebackground options instead. Offending lines: "
            + ", ".join(map(str, offenders)),
        )


if __name__ == "__main__":
    unittest.main()
