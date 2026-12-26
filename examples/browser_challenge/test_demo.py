import asyncio
import json
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, Mock

from . import demo


class DemoTest(unittest.TestCase):
    def check_cli(self, code, status, attempts, *args):
        proc = subprocess.run(
            [sys.executable, str(Path(__file__).with_name("demo.py")), *args],
            capture_output=True, text=True, timeout=40,
        )
        self.assertEqual(proc.returncode, code, proc.stderr + proc.stdout)
        result = json.loads(proc.stdout)
        self.assertEqual((result["status"], result["attempts"]), (status, attempts))

    def test_permission(self):
        self.check_cli(2, "denied", 0)

    def test_confirm(self):
        self.check_cli(0, "verified", 1, "--authorize-mock")

    def test_retry(self):
        self.check_cli(0, "verified", 2, "--authorize-mock", "--scenario", "retry")

    def test_budget(self):
        self.check_cli(3, "handoff", 3, "--authorize-mock", "--scenario", "stuck")

    def test_manual(self):
        self.check_cli(3, "handoff", 0, "--authorize-mock", "--scenario", "unsupported")

    def test_bad_action(self):
        model = Mock(plan=AsyncMock(return_value=demo.Action("type", "confirm")))
        result = asyncio.run(demo.run(True, "success", model))
        self.assertEqual(result, demo.Result("handoff", "action rejected"))

    def test_wrong_origin(self):
        page = Mock(url="https://challenge.invalid.example/demo", frames=[None])
        with self.assertRaises(ValueError):
            asyncio.run(demo.observe(page))
        page.locator.assert_not_called()
