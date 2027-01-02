"""«Группы» (pages/exits-groups.js, FIND-scheme 14.11 LV14): «N устройств» of a group counts the devices routed to it, as
the CLI does — not the pins of its exits. A group with all its exits down has no pins, and the page said «0 устройств»
while 2 devices were routed there («нет выхода» on «Пользователи»). Until «Пользователи» are read — the pins, as before."""

import unittest

from tests.test_r14_nodes_ui import run_node
from tests import test_round16_ui as r16
from tests.test_round16_ui import HAS_NODE, eg


@unittest.skipUnless(HAS_NODE, "node is not installed")
class DevicesInGroupTest(unittest.TestCase):
    def test_lv14_by_route_not_by_pins(self):
        out = run_node(r16.GroupsPageTest.STUB + eg(("c", "rows"), ("c", "rowOf"), ("f", "devicesIn")) + """
K.R.exits = { loaded: true, data: { rows: [{ id: "a", devices: 0 }, { id: "b", devices: 0 }, { id: "m", devices: 3 }] } };
const g = { id: "g-123456", role: "abroad", tiers: [{ id: "t1", exits: ["a", "b"] }] };
const main = { id: "main", tiers: [{ id: "t1", exits: ["m"] }] };
const ru = { id: "g-abcdef", role: "ru", tiers: [{ id: "t1", exits: ["r"] }] };
const r = { pinsOnly: [devicesIn(g), devicesIn(main)] };
K.R.people = { loaded: true, data: { devices: [
  { id: "d1", net: { step: "last_block", group: "g-123456" }, ru_net: { step: "direct", group: null } },
  { id: "d2", net: { step: "last_block", group: "g-123456" }, ru_net: { step: "exit", group: "g-abcdef" } },
  { id: "d3", net: { step: "exit", group: "main" }, ru_net: { step: "none", group: "g-abcdef" } },
  { id: "d4", net: null, ru_net: { step: "direct", group: null } }] } };
r.byRoute = [devicesIn(g), devicesIn(main), devicesIn(ru)];
console.log(JSON.stringify(r));
""")
        self.assertEqual(out["pinsOnly"], [0, 3])                    # «Пользователи» not read yet: the pins
        self.assertEqual(out["byRoute"], [2, 1, 2])


if __name__ == "__main__":
    unittest.main()
