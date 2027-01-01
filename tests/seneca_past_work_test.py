"""Smoke-test lookup guidance. Replay answers separately with fixtures/seneca-past-work.md."""

from pathlib import Path
import unittest


class SenecaPastWorkTest(unittest.TestCase):
    def test_past_work_lookup(self):
        template = Path(__file__).resolve().parents[1] / 'gods/seneca/AGENTS.md'
        text = template.read_text(encoding='utf-8').lower()
        past = text.partition('\n## past work\n')[2].partition('\n## ')[0]
        self.assertTrue(past, 'Missing Seneca past-work instructions')
        guidance = ' '.join(past.split())

        for term in ('standups/', 'memory.md', 'friday', 'next weekday'):
            with self.subTest(term=term):
                self.assertIn(term, guidance)

        # Match the laptop collector's default and Monday lookbacks.
        self.assertRegex(guidance, r'\b1d\b')
        self.assertRegex(guidance, r'\bmonday\b[^.]*\b3d\b')
