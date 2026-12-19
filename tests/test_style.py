"""Enforce the project's Python size guidelines."""

import ast
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def python_files():
    return [
        ROOT / "app.py",
        *ROOT.glob("printer/*.py"),
        *ROOT.glob("tests/*.py"),
    ]


class StyleTests(unittest.TestCase):
    def test_lines_are_at_most_80_characters(self):
        for path in python_files():
            for number, line in enumerate(path.read_text().splitlines(), 1):
                with self.subTest(path=path.name, line=number):
                    self.assertLessEqual(len(line), 80)

    def test_functions_are_under_20_lines(self):
        for path in python_files():
            tree = ast.parse(path.read_text())
            for node in ast.walk(tree):
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    with self.subTest(path=path.name, name=node.name):
                        length = node.end_lineno - node.lineno + 1
                        self.assertLess(length, 20)


if __name__ == "__main__":
    unittest.main()
