"""Owner 11.12, «Правила»: the switch answers at once (optimistic, put back on a refusal or an open ⚠РФ question, the
answer after the consent is applied), built-ins deletable and back from the presets, smooth drag (no DOM move while
dragging, transform + transition, reduced motion), and the select arrow that flew on hover."""
import os
import re
import unittest

ROOT = os.path.join(os.path.dirname(__file__), "..", "lib", "kaskad", "panel", "static")


def _read(rel):
    with open(os.path.join(ROOT, rel), encoding="utf-8") as f:
        return f.read()


def _fn(js, name):
    m = re.search(r"\n  (?:async )?function %s\(" % name, js)
    assert m, name
    end = re.search(r"\n  }\n", js[m.end():])
    return js[m.start():m.end() + end.end()]


class RulesUiTest(unittest.TestCase):
    JS = _read("pages/rules-lists.js")
    CSS = _read("rules-lists.css")

    def test_toggle_is_optimistic_with_put_back(self):
        f = _fn(self.JS, "toggleRuleEnabled")
        self.assertIn("if (S.toggleBusy[id]) return;", f)
        self.assertLess(f.index("row.enabled = want;"), f.index("await runWithRfGate("))
        self.assertIn("putBack();", f)
        self.assertNotIn('await apiReq("GET", "/api/rules/doh")', f)      # no second round trip before the answer
        self.assertIn('"aria-busy": S.toggleBusy[item.id] ? "true" : null', self.JS)

    def test_rf_consent_answer_is_applied(self):
        f = _fn(self.JS, "runWithRfGate")
        self.assertIn("const late = await sendFn(rfPayload);", f)
        self.assertIn("onLate(late)", f)

    def test_delete_goes_through_rf_gate_everywhere(self):
        self.assertEqual(self.JS.count('apiReq("DELETE", "/api/rules/priority/items/'), 1)
        self.assertIn("runWithRfGate(send, fin)", _fn(self.JS, "deleteRule"))

    def test_presets_reuse_builtins(self):
        f = _fn(self.JS, "applyRulePreset")
        self.assertIn("if (cur && cur.enabled)", f)
        self.assertIn('apiReq("PUT", "/api/rules/priority/items/" + encodeURIComponent(id)', f)
        self.assertNotIn('"POST"', f)                                          # never a new (duplicate) rule
        self.assertIn("!isEdit ? buildRulePresets() : null", self.JS)
        for key in ("rl.presetsTitle", "rl.presetAds", "rl.presetRu", "rl.presetForce", "rl.presetTorrent",
                    "rl.presetOn", "rl.presetOnTip", "rl.presetAddTip", "rl.presetAlready", "rl.presetDone",
                    "rl.builtinDeleted"):
            for lang in ("ru", "en"):
                self.assertIn('"%s":' % key, _read("pages/rules-lists-i18n-%s.js" % lang), (lang, key))

    def test_smooth_drag_no_dom_move(self):
        m = re.search(r"function startRulePointerDrag\(.*?\n  }\n", self.JS, re.S)
        drag = m.group(0)
        self.assertNotIn("insertBefore", drag)
        self.assertIn('rowEl.style.setProperty("--rl-dy"', drag)
        self.assertIn('r.style.setProperty("--rl-shift"', drag)
        self.assertIn("settleRow(itemId, fromTop)", drag)
        self.assertIn("transform 150ms ease", self.CSS)
        self.assertRegex(self.CSS, r"@media \(prefers-reduced-motion: reduce\) \{\s*\.w2-rules\.is-dragging > \.w2-rule")
        self.assertIn("reducedMotion()", _fn(self.JS, "settleRow"))

    def test_select_arrow_not_reset_on_hover(self):
        css = _read("components.css")
        self.assertIn(".gx-input:hover { background-color: var(--field-hover); }", css)
        self.assertNotRegex(css, r"\.gx-input:hover \{[^}]*\bbackground:")
        self.assertIn("transition: box-shadow var(--dur), background-color var(--dur); }", css)


if __name__ == "__main__":
    unittest.main()
