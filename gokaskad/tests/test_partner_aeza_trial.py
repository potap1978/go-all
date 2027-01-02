"""Synthetic hourly pilot. No network, bot or provider calls."""
from unittest.mock import patch

from kaskad.exit_providers import aeza_trial as trial
from tests.helpers import RootCase


class TrialTests(RootCase):
    def setUp(self):
        super().setUp()
        with trial.control._db() as db:
            trial.register(db, dict(node_id="n-1234abcd", name="fixture", account_id="local",
                                    order_id="777", _choice="42:hour", host="192.0.2.7",
                                    product="govless", quote=dict(label="test")))
        self.row, = trial._all()

    def test_vless_exit_pinned(self):
        row = self.row
        self.assertEqual((row["node_product"], row["product"]), ("govless", 42))
        leg = dict(id="leg", kind="vless", family=4)
        node = dict(id=row["node"], state="ready", bound=True, addr4=row["host"], exits=[leg])
        with patch.object(trial.store, "load", return_value=dict(nodes=[node])), \
                patch.object(trial.exits, "load_snapshot", return_value={"exits": {"leg": {"state": "ok"}}}), \
                patch.object(trial.exits, "pool", return_value=[leg]), \
                patch.object(trial.node_install, "probe_leg", return_value=True) as probe:
            self.assertTrue(trial._probe(row))
            probe.assert_called_once_with(leg, row["host"], "govless")
            leg["id"] = "replacement"
            self.assertIsNone(trial._probe(row))
            self.assertEqual(probe.call_count, 1)

    def test_retry_until_confirmed(self):
        now = 1000 + trial.DURATION
        before = dict(self.row, last=now - 60, since=1000)
        self.assertTrue(trial._save(self.row, before))
        self.assertFalse(trial._save(self.row, self.row))
        offer = dict(state="offer", monthly="10", thirty_days="20", currency="RUB")
        with patch.object(trial, "_probe", return_value=True), \
                patch.object(trial.aeza_exit, "renewal_costs", return_value=offer), \
                patch("kaskad.bot.handlers_ai.send_hourly_offer", side_effect=[False, RuntimeError(), True]) as send, \
                patch.object(trial.time, "time") as clock:
            for delta in range(0, 1501, 60):
                clock.return_value = now + delta
                trial.maintain()
                trial.maintain()
                row, = trial._all()
                self.assertEqual(bool(row.get("notified")), delta >= 1200)
                self.assertEqual(send.call_count, 1 + int(delta >= 300) + int(delta >= 1200))
            self.assertNotIn("retry_at", row)
            self.assertNotIn("attempt", row)
