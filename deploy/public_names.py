"""Compile reviewed public dictionaries for one-time research, offline."""
import argparse
import hashlib
import json
import re
import unicodedata
from pathlib import Path


DIGESTS = {
    'countries': '8dceafff44ecad9636dafefe82f083a85a9cbefc96996cfd2d0ebbfa98a84854',
    'cities': '6314eb44b219d5ee5b1349f2228192d13ce1b91c65216c2ff73c3770998e60e3',
    'airlines': '4fca81ca8d8bbfb37eba3ee96d1223710ba82cbcd602a805b01537311c9e9079',
    'brands': 'e8f771a161d8455e64a5552aab4c86bb267d5481f9e01b9e3ea7eea208586a73',
}


def clean(value):
    text = unicodedata.normalize('NFC', value or '').replace(' — ', '-').replace('’', "'")
    if re.fullmatch(r"[А-Яа-яЁёa-zA-Z][А-Яа-яЁёa-zA-Z '-]{2,69}", text):
        return text.strip()


def compile_names(data):
    names = {}

    def add(key, name, aliases=()):
        phrase = clean(name)
        if not phrase or not re.fullmatch('[a-z][a-z0-9_]{1,63}', key):
            return
        for alias in (phrase, *aliases):
            spelling = clean(alias)
            if not spelling:
                continue
            words = re.sub("[ '-]+", ' ', spelling.lower().replace('ё', 'е')).strip()
            if len(words) < 3 or len(words.split()) > 8:
                continue
            entry = [key, phrase]
            previous = names.setdefault(words, entry)
            # A country and its capital, or an airline and its brand, can
            # produce the exact same query. Never pick between distinct cities.
            if previous and previous[1] == phrase and previous[0].split('_')[0] != key.split('_')[0]:
                continue
            if previous != entry:
                names[words] = None

    for kind, source in [('country', 'countries'), ('city', 'cities'), ('airline', 'airlines')]:
        for row in data[source]:
            english = (row.get('name_translations') or {}).get('en')
            cases = [re.sub('^(?:на|во?) ', '', form) for form in (row.get('cases') or {}).values() if form]
            add(kind + '_' + row['code'].lower(), row.get('name') or english, [english, *cases])
    for i, row in enumerate(data['brands']):
        add(f'brand_{i}', row['title'])
    add('alfa_travel', 'Альфа-Тревел', ['Alfa Travel', 'Альфа Трэвел', 'АльфаТревел', 'Альфа Травел', 'АльфаТравел'])
    add('aviasales', 'Авиасейлс', ['Aviasales'])
    add('yandex_travel', 'Яндекс Путешествия', ['Yandex Travel'])
    return {key: value for key, value in names.items() if value}


def build(root, dest):
    data = {}
    for name, digest in DIGESTS.items():
        raw = (root / f'{name}.json').read_bytes()
        if hashlib.sha256(raw).hexdigest() != digest:
            raise ValueError(f'Unreviewed dictionary: {name}')
        data[name] = json.loads(raw)
    names = compile_names(data)
    with dest.open('x', encoding='utf-8') as out:
        json.dump(names, out, sort_keys=True, ensure_ascii=False, separators=(',', ':'))
    print(len(names), 'aliases;', len({v[0] for v in names.values()}), 'public keys')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('inputs', type=Path)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    build(args.inputs, args.output)
