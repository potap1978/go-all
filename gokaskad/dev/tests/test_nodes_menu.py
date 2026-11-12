"""The SSH menu «Ноды выхода» (install.sh k3_exit_nodes_menu, SPEC-exit-node-install-key §7.2 п. 7): the last item
of «Выходы» (the numbers of the others stay), numbered choices, everything done by the core in the same terminal; only
the ids of the core's own answer go back to it as words; RU and EN texts."""

import json
import os
import re
import subprocess
import tempfile
import unittest

from tests.fakes_gw import INSTALL_SH
from tests.test_3351_cmdinj import function

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

STUBS = r'''
t() { printf '%s' "$1"; }
tf() { local k="$1"; shift; printf '%s' "$k $*"; }
k3_gw_head() { echo "== $1"; }
k3_gw_fold() { if [ $# -ge 2 ]; then echo "$1$2"; else sed "s/^/$1/"; fi; }
k3_term_filter() { cat; }
k3_gw_pause() { read -r _ || true; }
k3_bad_choice() { echo "BAD $1"; }
k3_read_num() { local a; read -r a || return 1; case "$a" in ""|0) return 1 ;; esac; K3_NUM=$a; }
k3_jq() { printf '%s' "$K3_GW_OUT" | jq -r "$@" 2>/dev/null; }
k3_gw() { K3_GW_OUT=$(k3ctl gw "$@" --json); K3_GW_RC=$?; K3_GW_ERR=""; return $K3_GW_RC; }
k3ctl() {
    printf '%s\n' "$*" >> "$CALLS"
    case "$*" in
        "gw exit-node list --json") cat "$LIST" ;;
        "gw exit-node list") echo "1) n-0123abcd  192.0.2.10:22 — готова" ;;
        *) echo "ran: $*" ;;
    esac
}
GREEN=; RED=; YELLOW=; NC=; DIM=; WHITE=; CYAN=
'''


class Menu(unittest.TestCase):

    def run_menu(self, nodes, keys):
        with tempfile.TemporaryDirectory() as d:
            calls, lst = os.path.join(d, "calls"), os.path.join(d, "list.json")
            with open(lst, "w") as f:
                json.dump({"ok": True, "nodes": nodes}, f)
            script = STUBS + function("k3_exit_nodes_menu") + "k3_exit_nodes_menu\n"
            r = subprocess.run(["bash", "-c", script], input=keys, capture_output=True, text=True, timeout=30,
                               env=dict(os.environ, CALLS=calls, LIST=lst))
            try:
                with open(calls) as f:
                    got = f.read().splitlines()
            except OSError:
                got = []
            return r.stdout, got

    def test_empty_list_offers_add_only(self):
        out, calls = self.run_menu([], "1\n\n0\n")
        self.assertIn(" 1) GWN_M_ADD", out)
        self.assertNotIn(" 2) ", out)
        self.assertIn("GWN_NONE", out)
        self.assertIn("gw exit-node add", calls)                       # the core asks everything itself

    def test_only_ids_of_the_core_go_back(self):
        nodes = [{"id": "n-0123abcd"}, {"id": "n-1; reboot"}, {"id": "$(id)"}]
        out, calls = self.run_menu(nodes, "4\n0\n")
        self.assertIn(" 4) GWN_M_DEL", out)
        self.assertIn("gw exit-node del n-0123abcd", calls)           # one valid node: no number asked
        self.assertFalse([c for c in calls if "reboot" in c or "$(" in c])

    def test_pick_a_node_by_number(self):
        nodes = [{"id": "n-0123abcd"}, {"id": "n-4567cdef"}]
        out, calls = self.run_menu(nodes, "3\n2\n\n2\n0\n\n0\n")
        self.assertIn("gw exit-node retry n-4567cdef", calls)
        self.assertNotIn("gw exit-node show n-0123abcd", calls)        # 0 at the number: back, nothing run
        out, calls = self.run_menu(nodes, "9\n0\n")
        self.assertIn("BAD GWX_BAD_RANGE 4", out)

    def test_last_in_the_exits_menu(self):
        src = function("k3_gw_exits_menu")
        i, j = src.index("k3_gw_acts_after subs groups"), src.index("acts+=(nodes)")
        self.assertLess(i, j)
        self.assertNotRegex(src[j + len("acts+=(nodes)"):], r"acts\+=\(")    # nothing after it: no number shifts
        self.assertIn("nodes) k3_exit_nodes_menu ;;", src)

    def test_texts_ru_en(self):
        keys = set(re.findall(r"\bt[f]? (GWN_[A-Z_]+|GWX_M_NODES)\b", function("k3_exit_nodes_menu") +
                              function("k3_gw_exits_menu")))
        self.assertTrue(keys >= {"GWN_TITLE", "GWN_M_ADD", "GWX_M_NODES"})
        for lang in ("ru", "en"):
            with open(os.path.join(ROOT, "lib", "kaskad", "i18n", "sh", "gwexit.%s.sh" % lang), encoding="utf-8") as f:
                cat = f.read()
            for k in keys:
                self.assertRegex(cat, r"(?m)^M_%s_%s='" % (lang, k), k)
        with open(INSTALL_SH, encoding="utf-8") as f:
            self.assertIn("M_ru_GWN_TITLE='Ноды выхода'", f.read())     # the generated block of install.sh


if __name__ == "__main__":
    unittest.main()
