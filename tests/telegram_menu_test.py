import os
from pathlib import Path
import subprocess
import tempfile
import unittest


class TelegramMenuTest(unittest.TestCase):
    def test_startup_cleanup_with_fake_bot_api(self):
        fixture = Path(__file__).resolve().with_name("telegram-menu.mjs")
        with tempfile.TemporaryDirectory() as home:
            subprocess.run(
                ["bun", "--no-install", str(fixture), home],
                cwd=home, env={"HOME": home, "PATH": os.environ["PATH"]},
                check=True, timeout=30,
            )
