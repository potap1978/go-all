"""Backlog 3.3.7.24, texts.

3. EN «Exit exit node key …» and «Exit exit node … is already being added» — a word said twice (left from the rename
   «server» -> «exit node»). The check is for the class: no word twice in a row in any EN catalog, web dictionary or
   README (its Latin words) («example example.com» — a word and a domain — is not a repeat)."""

# k3-select: files=lib/kaskad/i18n/catalog/en/*.json,lib/kaskad/panel/static/*-en.js,lib/kaskad/panel/static/*/*-en.js,README.md
import glob
import os
import re
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TWICE = re.compile(r"\b([A-Za-z]{2,})\s+\1\b(?![.\w-])", re.I)


def en_sources():
    out = glob.glob(os.path.join(ROOT, "lib", "kaskad", "i18n", "catalog", "en", "*.json"))
    out += glob.glob(os.path.join(ROOT, "lib", "kaskad", "panel", "static", "*-en.js"))
    out += glob.glob(os.path.join(ROOT, "lib", "kaskad", "panel", "static", "*", "*-en.js"))
    return out + [os.path.join(ROOT, "README.md")]                  # Latin words only: the RU text is not matched


class TwiceTest(unittest.TestCase):
    def test_no_word_twice_in_en_texts(self):
        files = en_sources()
        self.assertGreater(len(files), 10)
        bad = []
        for f in files:
            with open(f, encoding="utf-8") as fh:
                for i, line in enumerate(fh, 1):
                    bad += ["%s:%d %s" % (os.path.relpath(f, ROOT), i, m.group(0)) for m in TWICE.finditer(line)]
        self.assertEqual(bad, [])

    def test_the_two_strings(self):
        import json
        with open(os.path.join(ROOT, "lib", "kaskad", "i18n", "catalog", "en", "gw_nodes.json"), encoding="utf-8") as f:
            d = json.load(f)
        self.assertEqual(d["gw_nodes.ui.fp"], "Exit node key {type}: {fp}")
        self.assertEqual(d["gw_nodes.web.busy"], "Exit node {host} is already being added in another window.")


if __name__ == "__main__":
    unittest.main()
