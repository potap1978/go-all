"""Manual forward latency and monitor alerts prefer the same TCP destination."""

import os
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch

from kaskad.bot import handlers_fwd, handlers_tools
from kaskad.bot.lang import use_lang
from kaskad.bot.probe import Prober
from tests.test_i18n_terms_sh import INSTALL, bash4

IP = "203.0.113.5"
ROWS = [{"proto": "udp", "port": 53, "to": IP, "to_port": 51820},
        {"proto": "tcp", "port": 443, "to": IP, "to_port": 8443},
        {"proto": "tcp", "port": 9443, "to": IP, "to_port": 9443}]


class ManualPingTest(unittest.TestCase):
    def setUp(self):
        self.prober = Prober(Mock(), tcp_connect=Mock(return_value=20.0), sleep=lambda n: None)
        self.prober.icmp = Mock(return_value=4.0)
        self.prober.geoip = Mock(return_value=None)

    def test_probe_order_and_monitor(self):
        p = self.prober
        self.assertEqual(p.manual(IP, 3, 8443, "tcp"), ("TCP:8443", 20.0))
        p.icmp.assert_not_called()
        p.tcp_connect.assert_called_once_with(IP, 8443, 3)
        self.assertEqual(p.smart(IP, 3, 8443, "tcp"), ("TCP:8443", 20.0))
        p.icmp.assert_not_called()
        p.tcp_connect.side_effect = OSError()
        self.assertEqual(p.smart(IP, 3, 8443, "tcp"), ("ICMP", 4.0))
        p.icmp.return_value = None
        self.assertIsNone(p.smart(IP, 3, 8443, "tcp"))
        self.assertIsNone(p.manual(IP, 3, 8443, "tcp"))
        p.icmp.return_value = 4.0
        self.assertEqual(p.manual(IP, 3, 8443, "tcp"), ("ICMP", 4.0))

    def test_icmp_only_and_invalid_target(self):
        for port, proto in ((51820, "udp"), (None, "tcp"), (65536, "tcp"), (443, None)):
            self.assertEqual(self.prober.manual(IP, 3, port, proto), ("ICMP", 4.0))
            self.assertEqual(self.prober.smart(IP, 3, port, proto), ("ICMP", 4.0))
        self.assertIsNone(self.prober.manual("-f", 3, 8443, "tcp"))
        self.prober.tcp_connect.assert_not_called()

    def test_forward_wizard_no_mixed_average(self):
        self.prober.tcp_connect.side_effect = [None, 18.0, 22.0]
        result = self.prober.server(IP, 8443, "tcp")
        self.assertIsNone(result["avg"])
        for lang, avg in (("ru", "Среднее"), ("en", "Average")):
            with use_lang(lang):
                text = handlers_fwd.probe_text(result)
                self.assertIn("#1: 4.00ms [ICMP]", text)
                self.assertIn("[%s] <b>%s: 20.0" % ("TCP:8443", avg), text)
                self.assertIn("[ICMP] <b>%s: 4.00" % avg, text)
                self.assertEqual(text.count("0/3"), 1)

    @patch.object(handlers_tools.aliases, "read_all", return_value={})
    @patch.object(handlers_tools, "_targets", return_value=(ROWS, [IP]))
    def test_callbacks(self, targets, aliases):
        ctx = Mock()
        ctx.app.prober = self.prober
        ctx.app.stop_event.is_set.return_value = False
        ctx.job.side_effect = lambda name, run: run()
        ctx.send.return_value = {"message_id": 2}
        for lang, avg, short in (("ru", "Среднее", "Сред"), ("en", "Average", "Avg")):
            with use_lang(lang):
                self.prober.tcp_connect.side_effect = [20.0] + [None, 20.0] * 35
                handlers_tools.cb_ping_once(ctx, "po:" + IP)
                self.assertIn("[TCP:8443]", ctx.send.call_args[0][0])
                handlers_tools.cb_ping_10(ctx, "p10:" + IP)
                ten = ctx.edit.call_args[0][1]
                self.assertIn("[TCP:8443] <b>%s: 20.0" % avg, ten)
                self.assertIn("[ICMP] <b>%s: 4.00" % avg, ten)
                handlers_tools.cb_ping_60(ctx, "p60:" + IP)
                progress = ctx.app.safe.call_args[0][-1]
                self.assertIn("[TCP:8443] %s: 20.0" % short, progress)
                self.assertIn("[ICMP] %s: 4.00" % short, progress)
                tcp, icmp = ctx.edit.call_args[0][1].split("[ICMP]")
                self.assertIn("[TCP:8443]", tcp)
                self.assertIn(short + ": 20.0", tcp)
                self.assertIn(short + ": 4.00", icmp)
                self.assertIn("0/60", icmp)


class ShellPingTest(unittest.TestCase):
    def run_shell(self, body):
        with tempfile.TemporaryDirectory() as tmp:
            script = r'''
source "$1" --lib >/dev/null 2>&1 || exit 97
ip=203.0.113.5
exec 3>&2
get_rules_list() { printf '%s\n' "udp|53|$ip:51820" "tcp|9443|$ip:9443" "tcp|443|$ip:8443"; }
ping() { echo "icmp" >&3; echo "time=4.00 ms"; }
tcp_ping() { echo "tcp:$2" >&2; [ "$2" = 8443 ] && echo 20.00; }
sleep() { :; }
geoip_lookup() { echo '{}'; }
get_alias() { :; }
k3_fwd_server_name() { :; }
fmt_ip_short() { echo "$1"; }
clear() { :; }
make_ping_bar() { :; }
'''
            proc = subprocess.run([bash4(), "-c", script + body, "test", INSTALL],
                                  env=dict(os.environ, KASKAD_ROOT=tmp), input="", timeout=15,
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            return proc.stdout, proc.stderr

    def test_manual_and_monitor(self):
        out, trace = self.run_shell(r'''
manual_ping "$ip" 3 "$(get_ping_tcp_port "$ip")" tcp
manual_ping "$ip" 3 8080 tcp
manual_ping "$ip" 3 51820 udp
manual_ping "$ip" 3
smart_ping "$ip" 3 8443 tcp
smart_ping "$ip" 3
smart_ping "$ip" 3 51820 udp
smart_ping "$ip" 3 8080 tcp
''')
        self.assertEqual(out.splitlines(), ["TCP:8443|20.00"] + ["ICMP|4.00"] * 3 +
                         ["TCP:8443|20.00"] * 2 + ["ICMP|4.00"] * 2)
        self.assertEqual(trace.splitlines(), ["tcp:8443", "tcp:8080"] + ["icmp"] * 3 +
                         ["tcp:8443", "tcp:8443", "icmp", "tcp:8080", "icmp"])

    def test_monitor_threshold_and_method(self):
        out, _ = self.run_shell(r'''
MONITOR_DIR="$KASKAD_ROOT"
MONITOR_PID_FILE="$KASKAD_ROOT/test.pid"
printf 'MON_IP=%s\nMON_THRESHOLD=20\nMON_INTERVAL=10\n' "$ip" > "$MONITOR_DIR/test.conf"
log_action() { :; }
sleep() { exit 0; }
monitor_alert() { echo "ALERT $*"; }
tcp_ping() { echo "$latency"; }
for latency in 20.00 20.25; do
    rm -f "$MONITOR_DIR/.last_check_$ip"
    (monitor_daemon)
done
''')
        self.assertEqual(out.strip(), "ALERT %s 20.25 20 300 TCP:8443" % IP)

    def test_live_and_wizard(self):
        out, _ = self.run_shell(r'''
manual_ping_stats "ICMP|4" "TCP:8443|18" "TCP:8443|22"
tcp_ping() { [ "${count:-}" != 0 ] && [ "${n:-}" != 1 ] && echo 20.00; }
for K3_LANG in ru en; do
    probe_server_cli "$ip" 8443 tcp <<< ""
    probe_server_tg "$ip" 8443 tcp
    sleep() { if [ "${count:-0}" = 2 ]; then running=0; fi; }
    ping_live "$ip" <<< ""
done
''')
        self.assertTrue(out.startswith("TCP:8443|18.00|22.00|20.00\nICMP|4.00|4.00|4.00\n"), out)
        self.assertIn("(TCP:8443/ICMP)", out)
        for label in ("Среднее", "Average"):
            self.assertIn("[TCP:8443] <b>%s: 20.00" % label, out)
            self.assertIn("[ICMP] <b>%s: 4.00" % label, out)
        self.assertNotIn("14.67", out)
        self.assertNotIn("12.00ms", out)

    def test_legacy_bot(self):
        out, _ = self.run_shell(r"""
html_escape() { echo "$1"; }
kbd_back() { :; }
tg_send() { echo '{"result":{"message_id":1}}'; echo "$2" >&4; }
tg_edit() { echo "$3" >&4; }
exec 4>&1
tcp_ping() { [ "$2" = 8443 ] && [ "$n" != 1 ] && echo 20.00; }
for K3_LANG in ru en; do
    for action in po p10 p60; do
        bot_handle_callback 100 1 "" "$action:$ip"
        wait
    done
done
""")
        self.assertEqual(out.count("<code>20.00 ms</code> [TCP:8443]"), 2)
        for label in ("Среднее", "Average"):
            self.assertIn("[TCP:8443] <b>%s: 20.00" % label, out)
            self.assertIn("[ICMP] <b>%s: 4.00" % label, out)
        for label in ("Сред", "Avg"):
            self.assertIn("[TCP:8443] %s: 20.00" % label, out)
            self.assertIn("[ICMP] %s: 4.00" % label, out)
        self.assertIn("0/60", out)
