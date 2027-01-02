"""Partner website checklists and read-only panel options. No user-provided URLs."""
import re

from ..i18n import tr
from . import aeza, aeza_options, sessions

_ADMIN = "https://my.adminvps.ru"
_CLOUD = "https://client.cloudvps.by"
_AEZA = "https://my.aeza.net"
_WEB = {
    "adminvps": dict(cabinet=_ADMIN + "/clientarea.php", buy_domain="https://adminvps.ru/domains.php",
                     dns_a=_ADMIN + "/index.php?m=DNSManager2", change_ip=_ADMIN + "/index.php?m=enhancedsupport",
                     add_ipv4=_ADMIN + "/clientarea.php?action=services", tickets=_ADMIN + "/supporttickets.php"),
    "cloudvps": dict(cabinet=_CLOUD + "/clientarea.php", buy_domain="https://cloudvps.by/domains.php",
                     dns_a=_CLOUD + "/index.php?m=DNSManager2", change_ip=_CLOUD + "/submitticket.php",
                     add_ipv4=_CLOUD + "/clientarea.php?action=services", tickets=_CLOUD + "/supporttickets.php"),
    "aeza": dict(cabinet=_AEZA + "/", buy_domain=_AEZA + "/order/domain",
                 dns_a=_AEZA + "/domains", change_ip=_AEZA + "/services", add_ipv4=_AEZA + "/services", tickets=_AEZA + "/?support"),
}
_INVALID = {"ok": False, "code": "invalid"}


def guide(provider, action, target="", domain="", ipv4="", *, lang=None):
    """A plan for the operator. Generating one never sends or applies it."""
    if (not all(isinstance(x, str) for x in (provider, action, target, domain, ipv4))
            or provider not in _WEB or action not in _WEB[provider]):
        return dict(_INVALID)
    try:
        if action in ("cabinet", "tickets") and (target or domain or ipv4):
            return dict(_INVALID)
        if action in ("add_ipv4", "change_ip") and target and not re.fullmatch(r"[A-Za-z0-9][.A-Za-z0-9_-]{0,95}", target):
            return dict(_INVALID)
        if action in ("dns_a", "buy_domain") and target:
            target = aeza_options._host(target)
        if domain:
            domain = aeza_options._host(domain)
        if ipv4:
            ipv4 = aeza_options._ip(ipv4)
        if action == "dns_a" and target and domain and not (domain == target or domain.endswith("." + target)):
            return dict(_INVALID)
    except aeza._Stop:
        return dict(_INVALID)
    key = ("web_" + action if provider == "aeza" and action in ("add_ipv4", "dns_a", "change_ip") else action)
    return dict(ok=True, code="manual", manual=True, provider=provider, action=action, target=target,
                domain=domain, ipv4=ipv4, url=_WEB[provider][action], steps=tr("hosting." + key, lang))


def options(data):
    if not isinstance(data, dict):
        return dict(_INVALID)
    p, account, action = (data.get(k) for k in ("provider", "account_id", "action"))
    if not sessions.valid_profile(p, account) or account == "review_guest" or not isinstance(action, str):
        return dict(_INVALID)
    fields = set(data) - {"provider", "account_id", "action"}
    if action == "guide" and "task" in fields and fields <= {"task", "target", "domain", "ipv4", "lang"}:
        values = {k: data[k] for k in fields if k != "task"}
        if values.get("lang", "ru") in ("ru", "en"):
            return guide(p, data["task"], **values)
    if action == "resolve" and fields == {"domain"}:
        from ..site import dns
        try:
            name = aeza_options._host(data["domain"])
        except aeza._Stop:
            return dict(_INVALID)
        state, addresses = dns.query(name, dns.A)
        return dict(ok=state != "fail", code="unavailable" if state == "fail" else state,
                    domain=name, addresses=sorted(set(addresses)))
    if p != "aeza":
        return dict(_INVALID)
    if not fields:
        if action == "browser":
            from . import aeza_web
            return aeza_web.check()
        reader = {"ipv4_choices": aeza_options.ipv4_choices, "domain_choices": aeza_options.domain_choices,
                  "hour_limits": aeza_options.hour_limits}.get(action)
        if reader:
            return reader(account)
    if action in ("records", "domain_check") and fields == {"target"}:
        try:
            name = aeza_options._host(data["target"])
        except aeza._Stop:
            return dict(_INVALID)
        return (aeza_options.records if action == "records" else aeza_options.domain_check)(account, name)
    return dict(_INVALID)


def support(data, principal):
    from . import tickets
    if not isinstance(data, dict):
        return dict(_INVALID)
    p, account, step = (data.get(k) for k in ("provider", "account_id", "step"))
    if not sessions.valid_profile(p, account) or account == "review_guest":
        return dict(_INVALID)
    fields = set(data) - {"provider", "account_id", "step"}
    if step == "list" and fields <= {"page"}:
        return tickets.list_tickets(p, account, page=data.get("page", 1))
    if step == "read" and fields == {"ticket_id"}:
        return tickets.read_ticket(p, account, data["ticket_id"])
    expected = {"ticket_id", "text", "revision"}
    if step == "confirm":
        expected.update(("approval_id", "draft_id"))
    if step in ("prepare", "confirm") and fields == expected:
        send = tickets.confirm_reply if step == "confirm" else tickets.prepare_reply
        return send(p, account, **{k: data[k] for k in expected}, actor="panel", principal=principal)
    return dict(_INVALID)
