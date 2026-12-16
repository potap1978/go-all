"""K3 ping consumers. Run from a checkout with python3 tools/check_ping.py [gw ui host browser paths]."""
import os
from pathlib import Path
import subprocess
import sys


ROOT = Path(__file__).resolve().parents[1]
# Use explicit modules so a renamed or missing test cannot silently reduce coverage.
SUITES = {
    "paths": """
        tests.test_pilot_pro_install tests.test_partner_node_install tests.test_partner_aeza_trial
        tests.test_partner_aeza_exit tests.test_partner_pilot_process tests.test_exit_automation
        tests.test_gw_vless tests.test_panel_scheme tests.test_panel_scheme_now
        tests.setup.test_setup_static tests.test_i18n_gw_net tests.gw.test_tt_bridge
        tests.gw.test_s1_b4 tests.gw.test_q_r2 tests.test_3318_answer_first
        tests.test_panel_js_contract tests.test_hunt_user_words
    """.split(),
    "browser": """
        tests.panel.test_exfit_chrome tests.panel.test_exits_still_chrome tests.panel.test_groups_names_chrome
        tests.panel.test_scheme_chrome tests.test_panel_order_chrome
    """.split(),
    "gw": """
        tests.gw.test_3316_cfg tests.gw.test_assign tests.gw.test_collect_activity tests.gw.test_collect_au5
        tests.gw.test_collect_host tests.gw.test_collect_s1 tests.gw.test_exit_latency tests.gw.test_ge_api
        tests.gw.test_ge_fix tests.gw.test_ge_speed_up tests.gw.test_ge_speedq tests.gw.test_ge_speedq_cli
        tests.gw.test_group_layouts tests.gw.test_groups_now_lv9 tests.gw.test_health tests.gw.test_hostmon
        tests.gw.test_hostmon_port tests.gw.test_hostpeople tests.gw.test_hostping tests.gw.test_hostprobe
        tests.gw.test_http_groups tests.gw.test_it1_group_drop tests.gw.test_it1_group_drop_cli
        tests.gw.test_kt1b tests.gw.test_live_ranks tests.gw.test_live_watch tests.gw.test_metrics
        tests.gw.test_metrics_activity tests.gw.test_metrics_bench tests.gw.test_metrics_host
        tests.gw.test_metrics_migrate tests.gw.test_n3_exit_dup tests.gw.test_node_ru tests.gw.test_order_cli
        tests.gw.test_pins tests.gw.test_policy tests.gw.test_policy_init tests.gw.test_probe_fetch
        tests.gw.test_probe_history tests.gw.test_probe_history_migrate tests.gw.test_probe_run
        tests.gw.test_probe_targets_doh tests.gw.test_probe_unit tests.gw.test_q_r3 tests.gw.test_rc34_dualstack
        tests.gw.test_ru_groups_logic tests.gw.test_ru_probe_lazy tests.gw.test_s1_q4_r3 tests.gw.test_s1_t10
        tests.gw.test_tcp_decisions tests.gw.test_tg_proxy tests.gw.test_tgproxy_paths34 tests.gw.test_tt_issue
        tests.gw.test_v6_probe tests.gw.test_v6cap tests.gw.test_w1_r1_1b tests.gw.test_w1_r2_1b
        tests.gw.test_w1w2_gap_a
    """.split(),
    "ui": """
        tests.panel.test_3312_young_why tests.panel.test_exits_dial_change tests.panel.test_ge_speedq_api
        tests.panel.test_group_layouts_api tests.panel.test_groups_devices_count tests.panel.test_host_bench_api
        tests.panel.test_host_nic_drops tests.panel.test_host_notification_history
        tests.panel.test_hunt_user_strip tests.panel.test_it1_logic tests.panel.test_it1_n4_probes
        tests.panel.test_ovb_live tests.panel.test_ovb_r3 tests.panel.test_panel_get_runs
        tests.panel.test_panel_host tests.panel.test_panel_notify tests.panel.test_panel_ovb
        tests.panel.test_panel_policy tests.panel.test_panel_policy_r2 tests.panel.test_panel_score
        tests.panel.test_panel_score_rules tests.panel.test_panel_share tests.panel.test_panel_t1_api
        tests.panel.test_panel_tt tests.panel.test_scheme_groups tests.panel.test_scheme_ru_groups
        tests.panel.test_speed_core tests.panel.test_speed_js tests.panel.test_speed_quiet
        tests.panel.test_speed_routes tests.panel.test_speed_texts tests.panel.test_w1_r2_1d
        tests.test_33710_migration tests.test_33712_release tests.test_33714_fixes tests.test_337_release
        tests.test_gw_awgkmod tests.test_gw_exits tests.test_gw_exitsubs tests.test_gw_net tests.test_gw_tg1
        tests.test_i18n_gw tests.test_i18n_gw_exits tests.test_i18n_web tests.test_it1_groups
        tests.test_it1_logic_panel tests.test_it1_t1_migration tests.test_it1_t2_panel tests.test_mcp
        tests.test_panel_contract tests.test_panel_diag tests.test_panel_diag_now tests.test_panel_diag_screen
        tests.test_panel_groups_exits tests.test_panel_live_s1 tests.test_panel_notify_kinds
        tests.test_panel_notify_missing tests.test_panel_order tests.test_panel_order_kit
        tests.test_panel_share_gif tests.test_panel_static tests.test_qs330c_live3 tests.test_ru_groups_card
        tests.test_33713_release tests.panel.test_panel_api tests.test_gw_ops
    """.split(),
    "host": """
        tests.bench.test_channel tests.bench.test_channel_run tests.bench.test_geo tests.bench.test_parse
        tests.bench.test_rel_batch tests.bench.test_repeat_only tests.bench.test_run
        tests.bench.test_score_history tests.bench.test_share tests.bench.test_spool tests.bench.test_suite
        tests.bot.test_forwards tests.bot.test_gateway tests.bot.test_gateway_direct_ok
        tests.bot.test_gateway_hy2 tests.bot.test_gateway_tt tests.bot.test_manual_ping tests.bot.test_monitor
        tests.bot.test_monitor_cfg tests.bot.test_monitor_delay tests.bot.test_monitor_rf
        tests.bot.test_monitor_ru tests.bot.test_monitor_rules tests.bot.test_monitor_thresholds
        tests.bot.test_monitor_watch tests.bot.test_receiver tests.mcp.test_ai_operations tests.mcp.test_rc34
        tests.mcp.test_w2_2e_ai_mcp tests.setup.test_setup_core tests.test_22a_ui tests.test_egress_parse_s1
        tests.test_group_layouts_panel tests.test_host_cli tests.test_lay2_levels_ui tests.test_live_smoke
        tests.test_r15_regroup tests.test_round16_ui tests.test_round17_ui tests.test_s1_kt2b
        tests.test_s1_t1_exit_kind tests.test_score tests.test_score_abs tests.test_score_abs_calib
        tests.test_score_b6 tests.test_score_cases tests.test_score_dev tests.test_score_drop
        tests.test_score_fresh tests.test_score_guard tests.test_score_own tests.test_score_stab
        tests.test_share_migration tests.test_t11_rev3_s1 tests.test_t11_rev_s1 tests.test_texts_rules
        tests.test_tg_proxy_ui tests.test_uiA2_exits tests.test_w2_post_merge_wiring
    """.split(),
}


def main(names):
    if set(names).difference(SUITES):
        sys.exit("Usage: python3 tools/check_ping.py [gw ui host browser paths]")
    env = dict(os.environ, PYTHONPATH=str(ROOT / "lib"), PYTHONDONTWRITEBYTECODE="1")
    failed = []
    for name in names or SUITES:
        modules = SUITES[name]
        print(f"=== {name} ({len(modules)}) ===", flush=True)
        if subprocess.call([sys.executable, "-m", "unittest", "-v", *modules], cwd=ROOT, env=env):
            failed.append(name)
    if failed:
        sys.exit("Failed: " + ", ".join(failed))


if __name__ == "__main__":
    main(sys.argv[1:])
