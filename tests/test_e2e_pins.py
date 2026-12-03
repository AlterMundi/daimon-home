import importlib.util
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("e2e_pins", ROOT / ".github" / "scripts" / "e2e_pins.py")
e2e_pins = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(e2e_pins)


class PinRefresh(unittest.TestCase):
    def test_reads_and_rewrites_each_workflow_pin(self):
        text = e2e_pins.WORKFLOW.read_text()
        pins = e2e_pins.read_pins(text)
        self.assertEqual(set(pins), {"proyeccion", "holodeck", "gateway"})
        heads = {name: format(i, "x") * 40 for i, name in enumerate(pins, 1)}
        updated = e2e_pins.write_pins(text, heads)
        self.assertEqual(e2e_pins.read_pins(updated), heads)
        self.assertEqual(updated.count("\n"), text.count("\n"))
        self.assertEqual(e2e_pins.write_pins(updated, pins), text)

    def test_refuses_an_invalid_head(self):
        text = e2e_pins.WORKFLOW.read_text()
        with self.assertRaises(ValueError):
            e2e_pins.write_pins(text, {"holodeck": "main"})
        with self.assertRaises(ValueError):
            e2e_pins.write_pins(text, {"other": "a" * 40})


if __name__ == "__main__":
    unittest.main()
