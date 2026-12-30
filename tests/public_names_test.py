import json
import tempfile
import unittest
from pathlib import Path


class PublicNames(unittest.TestCase):
    def test_only_unambiguous_public_names_and_cases_become_search_terms(self):
        from deploy.public_names import compile_names
        data = dict(countries=[dict(name='Шри-Ланка', code='LK', cases={'vi': 'на Шри-Ланку'},
                                    name_translations={'en': 'Sri Lanka'}), dict(name='Сингапур', code='SG')],
                    cities=[dict(name='Коломбо', code='CMB', country_code='LK'),
                            dict(name='Сингапур', code='SIN', country_code='SG'),
                            dict(name='Спрингфилд', code='SPI', country_code='US'),
                            dict(name='Спрингфилд', code='SGF', country_code='US')],
                    airlines=[dict(name=None, code='EK', name_translations={'en': 'Emirates'})],
                    brands=[dict(title=s) for s in ['Airbnb', 'Emirates', 'evil.org', 'ABC123', 'https://x', 'a@b', 'A\nB']])
        result = compile_names(data)
        for alias in ['шри ланку', 'sri lanka', 'шри ланка']:
            self.assertEqual(result.get(alias), ['country_lk', 'Шри-Ланка'])
        self.assertEqual(result['коломбо'], ['city_cmb', 'Коломбо'])
        self.assertEqual(result.get('сингапур'), ['country_sg', 'Сингапур'])
        self.assertEqual(result['emirates'], ['airline_ek', 'Emirates'])
        self.assertEqual(result['альфа тревел'][1], 'Альфа-Тревел')
        self.assertEqual(result.get('альфа травел'), ['alfa_travel', 'Альфа-Тревел'])
        self.assertEqual(result['airbnb'][1], 'Airbnb')
        self.assertNotIn('спрингфилд', result)
        self.assertNotRegex(json.dumps(result), r'evil|ABC123|https|a@b|A\\nB')

    def test_changed_dictionary_is_rejected_before_output(self):
        from deploy.public_names import build
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name in ('countries', 'cities', 'airlines', 'brands'):
                (root / f'{name}.json').write_text('[]')
            with self.assertRaises(ValueError):
                build(root, root / 'names.json')
            self.assertFalse((root / 'names.json').exists())
