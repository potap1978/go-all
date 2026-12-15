"""Absolute MCP Wave 2 extensions, Hard Security Blacklist, and Bearer Token Scopes.

Provides:
- Physical Hard Blacklist checks (``uninstall``, panel password/sessions/cookies,
  reading ``/etc/kaskad/secrets.json`` or private keys) unreachable under any token/prompt.
- Bearer token scope matching (``mcp:read``, ``users:write``, ``exits:write``, ``mcp:operator``).
- In-process Wave 1 + Wave 2 parity handlers dispatched through ``kaskad.mcp.server.Server``
  with identical parameter validation, ``confirm`` / ``phrase`` checks, ``state.lock``,
  and ``/var/log/kaskad-mcp.log`` ``0600`` audit trail.
"""

import importlib
import inspect
import json
import os
import re
import sys
import time

from .. import errors, forwards, paths, secrets, state, sysrun, util
from ..errors import KaskadError
from ..i18n import tr, use_lang

SCOPE_DENIED_CODE = -32001

# Physical Hard Blacklist: never exposed in tools/list, never callable via tools/call
HARD_BLACKLIST_TOOLS = frozenset((
    "uninstall",
    "kaskad_uninstall",
    "system_uninstall",
    "panel_password",
    "panel_password_set",
    "panel_sessions",
    "panel_cookies",
    "panel_link",
    "panel_url",
    "secrets_read",
    "secrets_dump",
    "secrets_export",
    "private_keys_read",
    "mcp_key_add",
    "mcp_key_del",
    "awg_export_raw",
))

HARD_BLACKLIST_CMDS = frozenset((
    "uninstall",
    "panel password",
    "panel link",
    "panel remove",
    "site panel-url",
    "site panel-path rotate",
    "gw awg export",
    "mcp key add",
    "mcp key del",
    "net teardown",
))

_BLACKLIST_NAME_RE = re.compile(
    r"(?:^(?:kaskad_|system_|full_)?uninstall$"
    r"|(?:^|_)(?:panel_password|panel_session|panel_cookie|secrets_json|read_secrets|raw_privkey)(?:$|_))",
    re.IGNORECASE,
)

_BLACKLIST_VALUE_RE = re.compile(
    r"(?:/etc/kaskad/secrets\.json\b|(?<![A-Za-z0-9_])secrets\.json\b|/etc/kaskad/panel/password\.json\b|"
    r"/root/\.ssh/|authorized_keys\b|/etc/shadow\b|id_ed25519\b|id_rsa\b)",
    re.IGNORECASE,
)

SCOPE_MAP = {
    "readonly": "mcp:read",
    "read": "mcp:read",
    "mcp:read": "mcp:read",
    "users": "users:write",
    "users:write": "users:write",
    "exits": "exits:write",
    "exits:write": "exits:write",
    "operator": "mcp:operator",
    "full": "mcp:operator",
    "admin": "mcp:operator",
    "*": "mcp:operator",
    "mcp:operator": "mcp:operator",
}

_USERS_PREFIXES = (
    "user_",
    "users_",
    "person_",
    "device_",
    "devices_",
    "page_",
    "pages_",
    "sub_",
    "ugroups_",
    "template_",
    "templates_",
)

_EXITS_PREFIXES = (
    "exit_",
    "exits_",
    "group_",
    "default_route_",
    "rules_",
    "speedtest_",
    "traffic_trace",
    "gateway_exit_src",
    "bot_proxy",
)


def is_hard_blacklisted(tool_name, arguments=None, cmd=None):
    """Return True if tool_name, cmd, or requested action hits the Hard Blacklist."""
    name = str(tool_name or "").strip().lower()
    if not name:
        return False
    if name in HARD_BLACKLIST_TOOLS or _BLACKLIST_NAME_RE.search(name):
        return True
    if cmd:
        joined = " ".join(str(x).strip().lower() for x in cmd)
        if joined in HARD_BLACKLIST_CMDS:
            return True
    if isinstance(arguments, dict):
        act = str(arguments.get("action") or "").strip().lower()
        if act in ("uninstall", "secrets", "panel_password", "raw_secrets"):
            return True
    return False


def has_blacklisted_path(clean_args, stdin_text=None):
    """Return True if any parameter attempts to reference secrets.json, shadow, or SSH private keys."""
    if isinstance(stdin_text, str) and _BLACKLIST_VALUE_RE.search(stdin_text):
        return True
    if not isinstance(clean_args, dict):
        return False
    for val in clean_args.values():
        if isinstance(val, str) and _BLACKLIST_VALUE_RE.search(val):
            return True
    return False


def normalize_scopes(scopes):
    """Normalize a list/set/comma-string of scopes into canonical MCP scope names.

    Returns ``None`` only when ``scopes is None`` (unrestricted local/stdio server).
    Returns an empty ``frozenset()`` when explicit scopes contain zero MCP grants
    (e.g. ``['health:read']``), never escalating non-MCP tokens to ``mcp:read``.
    """
    if scopes is None:
        return None
    if isinstance(scopes, str):
        raw = [s.strip() for s in re.split(r"[\s,]+", scopes) if s.strip()]
    elif isinstance(scopes, (list, tuple, set, frozenset)):
        raw = [str(s).strip() for s in scopes if str(s).strip()]
    else:
        raw = []
    out = set()
    for item in raw:
        mapped = SCOPE_MAP.get(item.lower())
        if mapped:
            out.add(mapped)
    return frozenset(out)


def has_any_mcp_scope(scopes):
    """Return True if ``scopes`` contains at least one valid MCP capability."""
    norm = normalize_scopes(scopes)
    return True if norm is None else bool(norm)


def required_scope_for(tool, var=None):
    """Determine the minimum canonical scope required to invoke (tool, var)."""
    var = var or tool.variant(None)
    if var is not None and var.readonly and not tool.secret:
        return "mcp:read"
    name = tool.name
    if any(name == p or name.startswith(p) for p in _USERS_PREFIXES):
        return "users:write"
    if any(name == p or name.startswith(p) for p in _EXITS_PREFIXES):
        return "exits:write"
    return "mcp:operator"


def scope_allows(scopes, needed):
    """True when normalized ``scopes`` (or None for unrestricted local/stdio) grants ``needed``."""
    norm = normalize_scopes(scopes)
    if norm is None:
        return True
    if not norm:
        return False
    if "mcp:operator" in norm:
        return True
    if needed == "mcp:read":
        return bool(norm & frozenset(("mcp:read", "users:write", "exits:write", "mcp:operator")))
    return needed in norm


def tool_visible_for_scopes(tool, scopes):
    """True if at least one variant of ``tool`` is callable under ``scopes``."""
    if is_hard_blacklisted(tool.name, cmd=tool.cmd):
        return False
    norm = normalize_scopes(scopes)
    if norm is None:
        return True
    if not norm:
        return False
    if "mcp:operator" in norm:
        return True
    for var in tool.variants():
        if scope_allows(norm, required_scope_for(tool, var)):
            return True
    return False


# ── Wave 1 + Wave 2 In-Process Parity Handlers ─────────────────────────────

def _code_name(code):
    return {
        1: "error",
        2: "usage",
        3: "conflict",
        4: "rolled_back",
        5: "unsupported",
        6: "locked",
    }.get(int(code or 1), "error")


def _scrub_obj(node):
    """Ensure no raw secret values from secrets.json ever leak through MCP responses."""
    try:
        from ..ai import store as ai_store
        scrub = ai_store.scrub_secrets
    except Exception:  # noqa: BLE001
        scrub = util.redact
    if isinstance(node, dict):
        return dict((k, _scrub_obj(v)) for k, v in node.items())
    if isinstance(node, list):
        return [_scrub_obj(x) for x in node]
    if isinstance(node, str):
        return scrub(util.redact(node))
    return node


def _h_forward_edit(args):
    runner = sysrun.default_runner()
    res = forwards.edit(
        runner,
        args["proto"],
        args["port"],
        to=args.get("to"),
        to_port=args.get("to_port"),
        name=args.get("name"),
        family=args.get("family"),
        force=bool(args.get("force", False)),
        allow_duplicate=bool(args.get("allow_duplicate", False)),
    )
    return {
        "ok": True,
        "forward": res.get("forward"),
        "previous": res.get("previous"),
        "changed": bool(res.get("changed")),
        "warnings": list(res.get("warnings") or []),
    }


def _h_exit_balancer(args):
    from ..gw import policy, policy_ops

    act = args.get("action") or "show"
    gid = args.get("group") or policy.MAIN
    dry = bool(args.get("dry", False))
    view = policy_ops.view()
    pol, rev = view["policy"], view["rev"]
    grp = policy.group(pol, gid)
    if grp is None and (args.get("group") or act != "show"):
        raise KaskadError("Unknown exit group: %s" % gid, code=errors.USAGE)
    if act == "show":
        return {"ok": True, "rev": rev, "groups": [grp] if args.get("group") else pol["groups"]}
    runner = sysrun.default_runner()
    if act == "set_preset":
        res = policy_ops.reset(runner, preset=args["preset"], group=gid, want_rev=rev, dry=dry)
        return dict(res, ok=True)
    if act == "set_mode":
        if not grp.get("tiers"):
            raise KaskadError("Group has no tiers: %s" % gid, code=errors.USAGE)
        for tier in grp["tiers"]:
            tier["method"] = args["method"]
            if args.get("order") == "manual":
                tier["order"] = "manual"
            elif args.get("order") == "auto":
                tier.pop("order", None)
        grp["preset"] = policy.CUSTOM
    elif act == "probe_economy":
        grp.setdefault("checks", {})["pace"] = args["pace"]
        grp["preset"] = policy.CUSTOM
    else:
        raise KaskadError("Unknown action", code=errors.USAGE)
    res = policy_ops.set_policy(runner, pol, want_rev=rev, dry=dry)
    return dict(res, ok=True, group=gid)


def _h_exit_edit(args, stdin_text=None):
    from ..gw import policy_ops

    runner = sysrun.default_runner()
    cur = policy_ops.view()
    raw_key = stdin_text if stdin_text and stdin_text.strip() else None
    res = policy_ops.exit_edit(
        runner,
        args["id"],
        host=args.get("host"),
        port=args.get("port"),
        raw_key=raw_key,
        want_rev=cur.get("rev"),
        dry=bool(args.get("dry", False)),
    )
    return {
        "ok": True,
        "id": res.get("id"),
        "old_id": res.get("old_id"),
        "changed": bool(res.get("changed")),
        "host": util.redact(str(res.get("host") or "")),
        "group": res.get("group"),
        "tier": res.get("tier"),
        "rev": res.get("rev"),
        "warnings": list(res.get("warnings") or []),
    }


def _h_exit_mute(args):
    from ..gw import policy, policy_ops

    act = args.get("action") or "list"
    if act == "list":
        st = state.load()
        muted = sorted(policy.muted_exits(st))
        return {"ok": True, "muted_exits": muted}
    eid = args["id"]
    mute = act == "mute"
    if eid in policy_ops.pool_ids():
        cur = policy_ops.view()
        res = policy_ops.exit_set(
            sysrun.default_runner(),
            eid,
            want_rev=cur.get("rev"),
            via="mcp",
            mute_notify=mute,
        )
        return {"ok": True, "id": eid, "mute_notify": mute, "rev": res.get("rev")}
    with state.locked():
        st = state.load()
        gw = st.setdefault("gateway", {})
        ex = gw.get("exits")
        if not isinstance(ex, dict) or eid not in ex or not isinstance(ex[eid], dict):
            raise KaskadError("Exit not found: %s" % eid, code=errors.CONFLICT)
        ex[eid]["mute_notify"] = bool(mute)
        state.save(st)
    return {"ok": True, "id": eid, "mute_notify": mute, "rev": 1}


def _h_exit_regroup(args):
    from ..gw import policy, policy_ops

    gid = args.get("group") or policy.MAIN
    dry = bool(args.get("dry", False))
    res = policy_ops.group_regroup(sysrun.default_runner(), gid, dry=dry)
    return dict(res, ok=True, group=gid)


def _h_device_sub(args):
    from ..panel import userpage

    act = args.get("action") or "status"
    dev_ref = args["device"]
    if act == "status":
        return dict(userpage.dev_sub_status(dev_ref), ok=True)
    if act == "on":
        url = userpage.dev_sub_enable(dev_ref)
        return dict(userpage.dev_sub_status(dev_ref), ok=True, url=url)
    if act == "rotate":
        url = userpage.dev_sub_rotate(dev_ref)
        return dict(userpage.dev_sub_status(dev_ref), ok=True, url=url)
    if act == "off":
        was = userpage.dev_sub_disable(dev_ref)
        return dict(userpage.dev_sub_status(dev_ref), ok=True, changed=bool(was))
    raise KaskadError("Unsupported device_sub_manage action: %s" % act, code=errors.USAGE)


def _h_rules_lists(args):
    from ..rules import ops as rules_ops

    if not hasattr(rules_ops, "list_custom_lists"):
        raise KaskadError("Custom rule lists API (kaskad.rules.ops) is not available", code=errors.UNSUPPORTED)

    act = args.get("action") or "list"
    runner = sysrun.default_runner()
    rf = None
    if any(k in args for k in ("rf_consent", "confirm_not_rf", "orgs")):
        from .server import _nfc, phrase_texts
        from ..rules import rfgate
        phrase = _nfc(args.get("confirm_not_rf"))
        raw = args.get("orgs")
        orgs = rfgate.shown_orgs(raw.split(",")) if isinstance(raw, str) else None
        if "rf_consent" in args or not orgs or not phrase or phrase not in phrase_texts("rules.rf.consent"):
            raise KaskadError(tr("rules.cli.orgs_bad"), code=errors.USAGE)
        rf = rules_ops.rf_of(confirm=True, via="mcp", who="mcp", orgs=orgs, must_show=True)

    if act == "list":
        return rules_ops.list_custom_lists(include_entries=bool(args.get("include_entries", False)))
    if act == "get":
        return rules_ops.get_custom_list(args["id"])
    if act == "create" or (act == "upsert" and not args.get("id")):
        nm = args.get("name") or args.get("id") or "custom-list"
        kind = args.get("kind") or ("remote" if args.get("url") else "manual")
        return rules_ops.create_custom_list(
            runner,
            name=nm,
            kind=kind,
            entries=args.get("entries"),
            url=args.get("url"),
            pin_sha256=args.get("pin_sha256"),
            auto_update=args.get("auto_update"),
        )
    if act in ("update", "upsert"):
        kw = {}
        for k in ("name", "kind", "entries", "url", "pin_sha256", "auto_update"):
            if k in args and args[k] is not None:
                kw[k] = args[k]
        return rules_ops.update_custom_list(runner, args["id"], rf=rf, **kw)
    if act == "refresh":
        return rules_ops.refresh_custom_list(runner, args["id"], rf=rf)
    if act == "delete":
        return rules_ops.delete_custom_list(runner, args["id"])
    if act == "priority_get":
        return {"ok": True, "priority": rules_ops.get_priority()}
    if act in ("priority_add", "bind"):
        src = args.get("source") or ("custom:%s" % args["id"])
        nm = args.get("name") or args.get("id") or src
        return rules_ops.add_priority_item(
            runner,
            name=nm,
            source_val=src,
            action=args["route"],
            who=args.get("who") or "all",
            enabled=True if args.get("enabled") is None else bool(args["enabled"]),
            rf=rf,
        )
    if act == "priority_update":
        return rules_ops.update_priority_item(
            runner,
            args["id"],
            name=args.get("name"),
            source_val=args.get("source"),
            action=args.get("route"),
            who=args.get("who"),
            enabled=args.get("enabled"),
            rf=rf,
        )
    if act == "priority_delete":
        return rules_ops.delete_priority_item(runner, args["id"])
    if act == "dry_run":
        return dict(rules_ops.dry_run(args["target"], device_id=args.get("device")), ok=True)
    raise KaskadError("Unsupported rules_custom_lists action: %s" % act, code=errors.USAGE)


def _h_rules_doh(args):
    from ..rules import ops as rules_ops

    if not hasattr(rules_ops, "get_doh"):
        raise KaskadError("Public DoH control API (kaskad.rules.ops) is not available", code=errors.UNSUPPORTED)

    act = args.get("action") or "status"
    if act == "status":
        return {"ok": True, "doh": rules_ops.get_doh()}
    if act == "set":
        block_pub = args.get("block_public")
        if block_pub is None and "block_doh" in args:
            block_pub = args.get("block_doh")
        srv_en = args.get("server_enabled")
        return rules_ops.set_doh(sysrun.default_runner(), block_public=block_pub, server_enabled=srv_en)
    raise KaskadError("Unsupported rules_doh_manage action: %s" % act, code=errors.USAGE)


def _h_site_decoy(args):
    from ..site import ops as site_ops

    act = args.get("action") or "status"
    runner = sysrun.default_runner()
    if act == "status":
        doc = dict(site_ops.status(runner), ok=True)
        if hasattr(site_ops, "staging_status"):
            st_info = site_ops.staging_status()
            doc["staging"] = st_info.get("staging")
            doc["has_backup"] = bool(st_info.get("backup"))
        return doc
    if act == "check":
        return dict(site_ops.check(runner), ok=True)
    if act == "stage_github":
        if not hasattr(site_ops, "stage_github"):
            raise KaskadError("Decoy site staging API (kaskad.site.ops) is not available", code=errors.UNSUPPORTED)
        return site_ops.stage_github(
            runner,
            args.get("url") or "",
            commit_sha=args.get("commit_sha"),
            template_id=args.get("template_id"),
        )
    if act == "promote":
        if not hasattr(site_ops, "promote_staging"):
            raise KaskadError("Decoy site promotion API (kaskad.site.ops) is not available", code=errors.UNSUPPORTED)
        return site_ops.promote_staging(
            runner,
            confirm_sha=args["confirm_sha"],
            activate=bool(args.get("activate", False)),
            via="mcp",
        )
    if act == "rollback":
        if not hasattr(site_ops, "rollback_site"):
            raise KaskadError("Decoy site rollback API (kaskad.site.ops) is not available", code=errors.UNSUPPORTED)
        return site_ops.rollback_site(runner)
    raise KaskadError("Unsupported site_decoy_guard action: %s" % act, code=errors.USAGE)


def _call_set_user_limits(gw_limits, user_ref, payload, runner):
    sig = inspect.signature(gw_limits.set_user_limits)
    if "runner" in sig.parameters:
        return gw_limits.set_user_limits(user_ref, payload, runner=runner)
    return gw_limits.set_user_limits(user_ref, payload)


def _load_gw_limits():
    if "kaskad.gw.limits" in sys.modules:
        return sys.modules["kaskad.gw.limits"]
    try:
        return importlib.import_module("kaskad.gw.limits")
    except ImportError:
        raise KaskadError("User limits API (kaskad.gw.limits) is not available", code=errors.UNSUPPORTED)


def _h_user_limits(args):
    gw_limits = _load_gw_limits()

    act = args.get("action") or "get"
    user_ref = args.get("user")
    runner = sysrun.default_runner()

    if act == "get":
        if user_ref:
            return {"ok": True, "status": gw_limits.user_status(user_ref)}
        return {"ok": True, "users": gw_limits.all_statuses()}
    if not user_ref:
        raise KaskadError("Parameter 'user' is required", code=errors.USAGE)
    if act == "clear":
        doc = _call_set_user_limits(
            gw_limits,
            user_ref,
            {"quota_bytes": None, "expires_at": None, "max_ips": None},
            runner,
        )
        return {"ok": True, "status": doc}
    if act == "reset_quota":
        resume = True if args.get("resume") is None else bool(args["resume"])
        doc = gw_limits.reset_quota(user_ref, resume=resume, runner=runner)
        return {"ok": True, "status": doc}
    if act == "extend_expiry":
        days = int(args.get("expires_days") or 30)
        resume = True if args.get("resume") is None else bool(args["resume"])
        doc = gw_limits.extend_expiry(user_ref, days=days, resume=resume, runner=runner)
        return {"ok": True, "status": doc}
    if act == "set":
        payload = {}
        if "traffic_gb" in args and args["traffic_gb"] is not None:
            gb = int(args["traffic_gb"])
            payload["quota_gb"] = None if gb <= 0 else gb
        if "period" in args and args["period"] is not None:
            payload["period"] = args["period"]
        if "reset_day" in args and args["reset_day"] is not None:
            payload["reset_day"] = int(args["reset_day"])
        if "expires_days" in args and args["expires_days"] is not None:
            days = int(args["expires_days"])
            payload["expires_at"] = None if days <= 0 else int(time.time() + days * 86400)
        if "max_ips" in args and args["max_ips"] is not None:
            mips = int(args["max_ips"])
            payload["max_ips"] = None if mips <= 0 else mips
        if "ip_action" in args and args["ip_action"] is not None:
            payload["ip_action"] = "warn" if args["ip_action"] == "notify" else args["ip_action"]
        doc = _call_set_user_limits(gw_limits, user_ref, payload, runner)
        return {"ok": True, "status": doc}
    raise KaskadError("Unsupported user_limits_manage action: %s" % act, code=errors.USAGE)


def _h_user_stats_90d(args):
    gw_limits = _load_gw_limits()

    user_ref = args.get("user")
    if not user_ref:
        raise KaskadError("Parameter 'user' is required", code=errors.USAGE)
    rng = args.get("range")
    if not rng:
        days = int(args.get("days") or 90)
        if days <= 1:
            rng = "1d"
        elif days <= 7:
            rng = "7d"
        elif days <= 30:
            rng = "30d"
        else:
            rng = "90d"
    series = gw_limits.user_stats(user_ref, rng=rng)
    return dict(series, ok=True)


def _h_ai_mode(args):
    from ..ai import store as ai_store

    act = args.get("action") or "status"
    if act == "status":
        cfg = ai_store.load_config()
        return {
            "ok": True,
            "mode": cfg["mode"],
            "voice_scope": cfg["voice_scope"],
            "daily_token_limit": cfg["daily_token_limit"],
            "tokens_today": cfg["tokens_today"],
            "monthly_token_limit": cfg["monthly_token_limit"],
            "tokens_this_month": cfg["tokens_this_month"],
            "provider": cfg["provider"],
            "configured": ai_store.is_ai_configured(cfg),
        }
    updates = {}
    if act == "set_mode":
        updates["mode"] = args["mode"]
    elif act == "set_voice_scope":
        updates["voice_scope"] = args["voice_scope"]
    elif act == "set_budget":
        updates = {k: int(args[k]) for k in ai_store.TOKEN_LIMITS if k in args}
        if not updates:
            raise KaskadError("Supply daily_token_limit or monthly_token_limit", code=errors.USAGE)
    cfg = ai_store.save_config(updates)
    return {
        "ok": True,
        "mode": cfg["mode"],
        "voice_scope": cfg["voice_scope"],
        "daily_token_limit": cfg["daily_token_limit"],
        "monthly_token_limit": cfg["monthly_token_limit"],
    }


def _h_memory_search(args):
    from ..ai import memory as ai_memory

    hits = ai_memory.search_memory(args["query"], limit=int(args.get("limit") or 5))
    return {"ok": True, "query": args["query"], "results": hits}


def _h_memory_facts(args):
    from ..ai import memory as ai_memory

    act = args.get("action") or "list"
    if act == "list":
        return {"ok": True, "facts": ai_memory.list_facts()}
    if act == "pin":
        ai_memory.upsert_fact(args["key"], args["fact"], category="mcp")
        return {"ok": True, "pinned": args["key"], "fact": args["fact"]}
    if act == "unpin":
        removed = ai_memory.delete_fact(args["key"])
        return {"ok": True, "unpinned": args["key"], "removed": bool(removed)}
    raise KaskadError("Unsupported memory_facts action: %s" % act, code=errors.USAGE)


def _h_nic_drops(args):
    from ..gw import hostmon
    try:
        return hostmon.set_nic_drops(args.get("preset"))
    except ValueError:
        raise KaskadError("Invalid NIC drops preset", code=errors.USAGE)


HANDLERS = {
    "host_nic_drops": _h_nic_drops,
    "forward_edit": _h_forward_edit,
    "exit_balancer": _h_exit_balancer,
    "exit_edit": _h_exit_edit,
    "exit_mute": _h_exit_mute,
    "exit_regroup": _h_exit_regroup,
    "device_sub": _h_device_sub,
    "rules_lists": _h_rules_lists,
    "rules_doh": _h_rules_doh,
    "site_decoy": _h_site_decoy,
    "user_limits": _h_user_limits,
    "user_stats_90d": _h_user_stats_90d,
    "ai_mode": _h_ai_mode,
    "memory_search": _h_memory_search,
    "memory_facts": _h_memory_facts,
}


def execute_handler(handler_name, clean_args, stdin_text=None, lang="ru"):
    """Execute an in-process Wave 2 MCP handler and return a kaskadctl-shaped JSON dict."""
    fn = HANDLERS.get(handler_name)
    if fn is None:
        return {
            "ok": False,
            "error": "Unknown internal MCP handler: %s" % handler_name,
            "code": 1,
            "code_name": "error",
            "exit_code": 1,
        }
    try:
        with use_lang(lang if lang in ("ru", "en") else "ru"):
            if handler_name == "exit_edit":
                res = fn(clean_args, stdin_text=stdin_text)
            else:
                res = fn(clean_args)
    except KaskadError as exc:
        code = int(getattr(exc, "code", None) or 1)
        out = {
            "ok": False,
            "error": str(exc),
            "code": code,
            "code_name": _code_name(code),
            "exit_code": code,
        }
        if getattr(exc, "data", None):
            out["data"] = exc.data
        return _scrub_obj(out)
    except Exception as exc:  # noqa: BLE001
        return _scrub_obj({
            "ok": False,
            "error": str(exc),
            "code": 1,
            "code_name": "error",
            "exit_code": 1,
        })
    return _scrub_obj(res)
