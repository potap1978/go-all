"""Operations of the rules (docs/k3/SPEC-wave3.md §2) — the code ``kaskadctl rules``, the timer
(kaskad-gw-rules.service) and the panel share:

    update(runner, force)        download (no state lock) -> decode and check -> store (atomic, last good kept) ->
                                 apply to the live gateway under the state lock: table (gw_rd), the networks of
                                 Russia (gw_ru, a transaction of its own), xray (files for SOCKS5), dnsmasq
    load(runner, force)          the networks of Russia into gw_ru when the table lacks the stored lists
                                 (kaskad-gw-rules-load.timer; a pause after a failure)
    set_default(runner, p, rf, ver)       gateway.rules.default: ru_direct | all_exit (``ver`` — the version of the
                                 form «Правила», checked under the lock: 409 ``object_changed``)
    set_profile(runner, target, ref, p, rf)   rules of a user or a device: inherit | all_exit | ru_direct
    set_ru_via(runner, target, ref, via) / set_ru_via_many(runner, items)   «Российские сайты» (T15): inherit |
                                 direct | <gid> of a Russian group; no consent ⚠РФ asked or given; an item's
                                 ``ver`` (``ru_ver``, REV-3310 П1) — checked under the lock: 409 ``object_changed``
    consent(runner, rf)          the tick ⚠РФ alone («Подтвердить»: modes legacy, need, uncovered)
    set_blocks(runner, ads, torrent)      the switches «Реклама», «Торренты»
    status(st, runner)           what the lists are, what applies, the last update, ⚠РФ ``rf`` (read-only)

A new «Россия напрямую» needs the tick «обязуюсь не посещать экстремистские и террористические сайты, в том числе сайты компании Meta» (``rf`` = {"confirm", "via", "who",
"lang", "orgs"}): the check is ``rules.rfgate.check`` inside ``gw/ops._change`` — every path of a write goes there
(docs/k3/SPEC-stage1-rf-mark-builtin.md §3.5).

Changes of the model go through ``kaskad.gw.ops._change`` (load -> change a copy -> apply when the gateway is on
-> save): the same path as every ``kaskadctl gw`` change.

What an update refuses (the stored lists stay, ``status.json`` says why): a file whose sha256 differs from the
published one, that does not decode, a geoip with fewer than MIN_DIRECT networks of ``direct``, a geosite without
the categories of the rules, a geoip with less than half of the networks of the stored one (``--force`` takes
it). One source failing is a warning when the other part could be had or the stored lists stay.
"""

import json
import os
import re
import time

from .. import nft, secrets, state, sysrun, util
from ..errors import CONFLICT, USAGE, KaskadError
from ..gw import model
from ..i18n import fmt_datetime, tr
from . import attribution, custom, dat, lists, priority, rfgate, source, store, trackers
from . import apply as rapply

APPLY_LOCK_TIMEOUT = 120.0           # s: the timer's update waits for a long ``gw apply`` of the menu
MIN_DIRECT = 1000                    # networks of geoip ``direct`` below this — a broken release
MIN_TEXT = 1000
MIN_CATEGORIES = 5                   # categories of the rules a geosite must have
DROP_LIMIT = 0.5                     # a geoip with fewer networks than half of the stored ones is refused


def _runner(runner):
    return runner or sysrun.default_runner()


# ── checks of the downloaded data (raise -> the source is refused) ─────────

def _check_geoip(data):
    g = dat.geoip(data, [lists.GEOIP_DIRECT])
    n = len((g.get(lists.GEOIP_DIRECT.upper()) or {}).get("v4") or [])
    if n < MIN_DIRECT:
        raise util.err(ValueError, "rules.check.direct", n=n, min=MIN_DIRECT)


def _check_geosite(data):
    codes = set(c.lower() for c in dat.codes(data))
    known = [c for c in lists.CATEGORIES if c in codes]
    if len(known) < MIN_CATEGORIES:
        raise util.err(ValueError, "rules.check.categories", n=len(known), min=MIN_CATEGORIES)


def _check_text(data):
    nets, _ = lists.text_cidrs(data.decode("utf-8", "replace"))
    if len(nets) < MIN_TEXT:
        raise util.err(ValueError, "rules.check.text", n=len(nets), min=MIN_TEXT)


# ── building a version ─────────────────────────────────────────────────────

def _ranges_bytes(ranges):
    return ("".join(line + "\n" for line in lists.ranges_text(ranges))).encode("ascii")


def _geoip_part(got):
    data = got["data"]
    g = dat.geoip(data)
    direct = g.get(lists.GEOIP_DIRECT.upper()) or {}
    ranges, wide = lists.merge(direct.get("v4") or [])
    meta = {"source": got["source"], "url": got.get("url"), "tag": got.get("tag"), "date": got.get("date"),
            "sha256": got["sha256"], "size": len(data), "codes": sorted(g), "checked": util.now_iso(),
            "direct_v4": len(direct.get("v4") or []), "direct_v6": len(direct.get("v6") or []),
            "bad": direct.get("bad", 0)}
    from ..gw import v6net                       # П-4 (SPEC-V6T §6): «IPv6: N, отброшено: M» — сколько отбросит Р-5
    kernel = {"from": "geoip", "ranges": len(ranges), "cidrs": meta["direct_v4"], "v6": meta["direct_v6"],
              "wide": wide, "v6_dropped": lists.check6(direct.get("v6") or [], private=v6net.PRIVATE6)["dropped"]}
    return meta, kernel, _ranges_bytes(ranges)


def _text_part(got):
    nets, counts = lists.text_cidrs(got["data"].decode("utf-8", "replace"))
    ranges, wide = lists.merge(nets)
    meta = {"source": got["source"], "url": got.get("url"), "license": got.get("license"), "date": got.get("date"),
            "sha256": got.get("sha256"), "size": got.get("size"), "v4": len(nets), "v6": counts["v6"],
            "bad": counts["bad"], "checked": util.now_iso()}
    kernel = {"from": "text", "ranges": len(ranges), "cidrs": len(nets), "v6": counts["v6"], "wide": wide}
    return meta, kernel, _ranges_bytes(ranges)


def _geosite_part(got):
    data = got["data"]
    g = dat.geosite(data)
    cats = dict((code.lower(), lists.category(entries)) for code, entries in g.items())
    meta = {"source": got["source"], "url": got.get("url"), "tag": got.get("tag"), "date": got.get("date"),
            "sha256": got["sha256"], "size": len(data), "codes": sorted(g), "checked": util.now_iso()}
    dmeta = {"categories": dict((c, dict((k, len(v) if k == "domains" else v) for k, v in rec.items()))
                                for c, rec in sorted(cats.items())),
             "keyword": sum(r["keyword"] for r in cats.values()), "regexp": sum(r["regexp"] for r in cats.values()),
             "invalid": sum(r["invalid"] for r in cats.values())}
    text = json.dumps(cats, ensure_ascii=True, sort_keys=True, separators=(",", ":")) + "\n"
    return meta, dmeta, text.encode("ascii")


def when_utc(raw):
    """A moment for people: the common format of the language (fmt_datetime) in UTC, «UTC» said when the raw value
    carries its zone («2026-10-11T03:08:51Z» → «11.10, 03:08 UTC» / «Oct 11, 03:08 UTC»); a value it can't read — as
    is. Shared by the version label and «last update» of `rules status` (M6 332c №11)."""
    raw = "" if raw is None else str(raw)
    when = fmt_datetime(raw, utc=True)
    if when != raw and re.search(r"(?:[Zz]|[+-]\d\d:?\d\d)$", raw):
        when += " UTC"
    return when


def label(v):
    """«от 04.10, 09:42 UTC (geoip 202610040942)» / «of Oct 4, 09:42 UTC …» of a version, for people: the date in the
    common format of the language (fmt_datetime, T-M6-332b №7), a moment with its zone — in UTC and said so."""
    if v is None:
        return tr("rules.label.none")
    gi = v.meta.get("geoip") or v.meta.get("text") or {}
    when = when_utc(gi.get("date") or v.meta.get("created") or "")
    tag = gi.get("tag")
    return tr("rules.label.at", when=when or "?", tag=tr("rules.label.tag", tag=tag) if tag else "")


def _refuse_drop(cur, kernel):
    old = ((cur.meta.get("kernel") or {}).get("cidrs") or 0) if cur is not None else 0
    if old and (cur.meta.get("kernel") or {}).get("from") == "geoip" and kernel["cidrs"] < old * DROP_LIMIT:
        raise util.err(KaskadError, "rules.update.drop", n=kernel["cidrs"], old=old)


def _fetch_and_store(cur, force, http):
    http = http or source.Http()
    warnings = []                       # kept messages (util.msg): said in the answer, kept as codes in status.json
    known_ip = cur.sha256(store.GEOIP) if cur is not None else None
    known_site = cur.sha256(store.GEOSITE) if cur is not None else None
    gi = gs = None
    gi_err = gs_err = None
    try:
        gi = source.fetch_dat("geoip", http, known_ip, force, check=_check_geoip)
    except source.SourceError as e:
        gi_err = e
        warnings.append(util.msg("rules.update.geoip_failed", error=e))
    try:
        gs = source.fetch_dat("geosite", http, known_site, force, check=_check_geosite)
    except source.SourceError as e:
        gs_err = e
        warnings.append(util.msg("rules.update.geosite_failed", error=e))
    text = None
    if gi is None and (cur is None or not rapply.ready(cur)):     # no networks at all: the last resort
        try:
            text = source.fetch_text(http, check=_check_text)
            warnings.append(util.msg("rules.update.text_used", source=text["source"]))
        except source.SourceError as e:
            warnings.append(util.msg("rules.update.text_failed", error=e))
    new_ip = gi is not None and not gi.get("unchanged")
    new_site = gs is not None and not gs.get("unchanged")
    if not new_ip and not new_site and text is None:
        if gi is None and gs is None:
            raise util.err(KaskadError, "rules.update.none", geoip=gi_err, geosite=gs_err)
        return {"ok": True, "changed": False, "warnings": warnings, "version": cur.id if cur is not None else None}
    files = {}
    meta = {"created": util.now_iso(), "attribution": attribution()}
    if new_ip:
        meta["geoip"], meta["kernel"], files[store.RANGES] = _geoip_part(gi)
        if not force:
            _refuse_drop(cur, meta["kernel"])
        files[store.GEOIP] = gi["data"]
    elif cur is not None and cur.file(store.GEOIP):
        files[store.GEOIP] = cur.read(store.GEOIP)
        files[store.RANGES] = cur.read(store.RANGES)
        meta["geoip"] = dict(cur.meta.get("geoip") or {}, checked=util.now_iso() if gi else
                             (cur.meta.get("geoip") or {}).get("checked"))
        meta["kernel"] = cur.meta.get("kernel")
    elif text is not None:
        meta["text"], meta["kernel"], files[store.RANGES] = _text_part(text)
    elif cur is not None and cur.file(store.RANGES):
        files[store.RANGES] = cur.read(store.RANGES)
        meta["text"] = cur.meta.get("text")
        meta["kernel"] = cur.meta.get("kernel")
    if new_site:
        meta["geosite"], meta["domains"], files[store.DOMAINS] = _geosite_part(gs)
        files[store.GEOSITE] = gs["data"]
    elif cur is not None and cur.file(store.GEOSITE):
        files[store.GEOSITE] = cur.read(store.GEOSITE)
        if cur.file(store.DOMAINS):
            files[store.DOMAINS] = cur.read(store.DOMAINS)
        meta["geosite"] = dict(cur.meta.get("geosite") or {}, checked=util.now_iso() if gs else
                               (cur.meta.get("geosite") or {}).get("checked"))
        meta["domains"] = cur.meta.get("domains")
    v = store.commit(files, meta)
    return {"ok": True, "changed": True, "warnings": warnings, "version": v.id, "geoip": bool(new_ip),
            "geosite": bool(new_site), "text": text is not None}


def last_status():
    """status.json of the last update for a reader: the error and the warnings said again in the language of the call
    from their kept codes (``error_msg``, ``warnings_msg``; ``error``/``warnings`` — the text of the moment of writing,
    for readers of before 3.3.2 and records without codes). None before the first update."""
    doc = store.load_status()
    if not doc:
        return None
    doc = dict(doc)
    m = doc.pop("error_msg", None)
    if m:
        doc["error"] = util.redact(util.said(m))
    w = doc.pop("warnings_msg", None)
    if isinstance(w, list):
        doc["warnings"] = [util.redact(util.said(x)) for x in w]
    return doc


def _auto_refresh_custom_lists(resolve=None, opener=None, log=None):
    """Refresh ``auto_update == True`` remote HTTPS custom lists with bounded timeout, keeping previous pinned version
    on any fetch/SHA/parse error and enforcing ``rf_pending`` withholding on new unconsented ``rf_orgs`` (`S1`)."""
    log = log or util.log_action
    st_init = state.load()
    targets = [c for c in custom.stored_lists(st_init) if c["kind"] == "remote" and c.get("auto_update")]
    if not targets:
        return None

    summary = {"checked": len(targets), "changed": 0, "rf_pending": [], "errors": []}
    for rec in targets:
        lid = rec["id"]
        if not rec.get("url"):
            continue
        try:
            prepared = custom.prepare_payload(
                "remote",
                url=rec["url"],
                pin_sha256=rec["pin_sha256"],
                resolve=resolve,
                opener=opener,
                timeout=5,
                deadline=10,
            )
        except (KaskadError, OSError, ValueError) as e:
            err_txt = util.redact(str(e))[:200]
            summary["errors"].append({"id": lid, "error": err_txt})
            with state.locked():
                st_err = state.load()
                cur_err = custom.stored_lists(st_err)
                for item in cur_err:
                    if item["id"] == lid:
                        item["last_error"] = err_txt
                st_err.setdefault("gateway", {})[custom.STATE_KEY] = cur_err
                state.save(st_err)
            log("RULES custom-list auto-update failed: %s (%s)" % (lid, err_txt))
            continue

        prev_data = custom.load_list_data(lid)
        prev_sha = (prev_data["meta"].get("payload_sha256") if prev_data else None) or rec.get("sha256")
        did_change = prepared["parsed"]["sha256"] != prev_sha
        with state.locked():
            st_cur = state.load()
            cur = custom.stored_lists(st_cur)
            idx = next((i for i, x in enumerate(cur) if x["id"] == lid), None)
            if idx is None:
                continue
            uncov = (
                priority.uncovered_rf_orgs(st_cur, prepared["parsed"]["rf_orgs"])
                if priority.list_has_active_nonblock_rule(st_cur, lid)
                else []
            )
            custom.commit_list_version(lid, prepared["parsed"])
            new_rec = custom.build_record(
                lid,
                cur[idx]["name"],
                prepared,
                auto_update=cur[idx]["auto_update"],
                rf_pending=bool(uncov),
                rf_pending_orgs=uncov,
            )
            cur[idx] = new_rec
            st_cur.setdefault("gateway", {})[custom.STATE_KEY] = cur
            state.save(st_cur)
        if uncov:
            summary["rf_pending"].append({"id": lid, "orgs": uncov})
        if did_change:
            summary["changed"] += 1
            log("RULES custom-list auto-update: %s sha256=%s rf_pending=%s" % (
                lid, prepared["parsed"]["sha256"][:12], bool(uncov)))
    return summary


def update(runner=None, force=False, http=None, apply_live=True, lock_timeout=APPLY_LOCK_TIMEOUT, log=None,
           custom_resolve=None, custom_opener=None):
    """``kaskadctl rules update [--force]`` / the timer. Returns {"ok", "changed", "warnings", "version", "lists",
    "trackers", "apply"?} (``trackers`` — TORRENT-2, rules/trackers.py: the public tracker list, downloaded every time,
    its own last good copy; a new one is applied while «Торрент-трекеры и раздачи» is on). Also refreshes remote HTTPS
    custom lists with ``auto_update == True`` (`S1`). Raises KaskadError when
    nothing could be downloaded (the stored lists stay) and LockedError when an update is already running."""
    log = log or util.log_action
    with store.update_lock():
        cur = store.active()
        at = util.now_iso()
        trk = trackers.update(http)              # TORRENT-2: its own last good copies; never raises
        try:
            res = _fetch_and_store(cur, force, http)
        except KaskadError as e:
            store.save_status({"at": at, "ok": False, "changed": False, "error": util.redact(str(e)),
                               "error_msg": getattr(e, "msg", None), "kept": cur.id if cur is not None else None})
            with util.journal_lang():
                log(tr("rules.log.update_failed", error=util.said(getattr(e, "msg", None) or str(e)),
                       kept=tr("rules.log.kept", lists=label(cur)) if cur else ""))
            raise
        res["trackers"] = dict((k, trk[k]) for k in ("changed", "hosts", "ip4", "ip6"))
        torrent = rapply.torrent_on(state.load())
        if torrent:                              # the switch off — the list is not used, its failure is no news
            res["warnings"].extend(trk["warnings"])
        v = store.active()
        # ⚠РФ: the marks of the lists counted again when they are new, missing or stale — a failure is a warning, the
        # update stays done and the old result stays (REV-SPEC-stage1-fix-21 З-3); written under this update_lock
        res["rf_scan"] = rfgate.refresh_scan(v, locked=True)
        if not res["rf_scan"]["ok"]:
            res["warnings"].append(util.msg("rules.rf.scan_failed", error=res["rf_scan"].get("error")))
        kept = res["warnings"]
        res["warnings"] = [util.redact(util.said(w)) for w in kept]
        store.save_status({"at": at, "ok": True, "changed": res["changed"], "warnings": res["warnings"],
                           "warnings_msg": kept, "version": v.id if v else None})
    res["lists"] = label(v)
    auto_custom = _auto_refresh_custom_lists(resolve=custom_resolve, opener=custom_opener, log=log)
    custom_changed = False
    if auto_custom is not None:
        res["custom_lists"] = auto_custom
        custom_changed = auto_custom["changed"] > 0
        for err_rec in auto_custom["errors"]:
            res["warnings"].append("%s: %s" % (err_rec["id"], err_rec["error"]))
    with util.journal_lang():                   # the journal: the language of the server, words of the codes too
        said = "; ".join(util.redact(util.said(w)) for w in kept)
        if res["changed"]:
            k = (v.meta.get("kernel") or {}) if v is not None else {}
            log(tr("rules.log.updated", lists=label(v), cidrs=k.get("cidrs", "—"), ranges=k.get("ranges", "—"),
                   warnings=("; " + said) if kept else ""))
        elif kept:
            log(tr("rules.log.unchanged", warnings=said))
    if apply_live and (res["changed"] or (trk["changed"] and torrent) or custom_changed):
        res["apply"] = apply_system(runner, lock_timeout)
    return res


def apply_system(runner=None, lock_timeout=APPLY_LOCK_TIMEOUT):
    """New lists into the running gateway (as the collector does for a new pool): the table (gw_rd; no ranges in
    it), then the networks of Russia in a transaction of their own (``ensure_kernel``: gw_ru + gw_ru_ver, ``nft -f``
    with a timeout, never ``nft -c``), xray (files and rules of SOCKS5), dnsmasq (its lines). Nothing when the
    gateway is off. Failures are warnings: the lists are stored; a load that failed is tried again by
    kaskad-gw-rules-load.timer after its pause."""
    from ..gw import dns, exits, net, xray
    from ..gw import sys as gsys
    runner = _runner(runner)
    with state.locked(timeout=lock_timeout):
        st = state.load()
        if not model.enabled(st) or st.get("engine") != "nft":
            return {"applied": False, "warnings": []}
        res = {"applied": True, "warnings": []}
        try:
            nft.apply(st, runner)
        except KaskadError as e:
            res["warnings"].append(tr("rules.apply.table", error=e))
        res["kernel"] = rapply.ensure_kernel(runner, st, force=True)
        if res["kernel"]["action"] == "failed":
            res["warnings"].append(tr("rules.apply.kernel", error=res["kernel"].get("error")))
        sec = secrets.load()
        try:
            pool = exits.pool(runner, roles=exits.ROLES)     # REV-q-int З-1: the Russian exits too (gr-, TPROXY)
        except KaskadError as e:
            res["warnings"].append(tr("rules.apply.pool", error=e))
            return res
        dec = None
        try:                                   # stage 1 (§2.4, REV-s1-t5 С1): the decision of the collector, a number
            res["xray"], dec = xray.apply_now(st, sec, runner, pool)        # of the render under this state lock
            # what xray says (no gw_xports, VLESS cut…) — shown by «rules update» too, as by gw/ops._apply (REV-s1-b3 П3)
            for w in list(res["xray"].get("warnings") or []) + list(res["xray"].get("notes") or []):
                if w and w not in res["warnings"]:
                    res["warnings"].append(w)
        except KaskadError as e:
            res["warnings"].append(tr("rules.apply.xray", error=e))
            if (getattr(e, "data", None) or {}).get("ru_closed"):      # SEC-s1-r2 З2: the old config is stopped
                res["warnings"].append(tr("gw_xray.warn.ru_closed"))
            elif (getattr(e, "data", None) or {}).get("ru_open"):      # REV-s1-b5 П1: … and xray did not stop
                res["warnings"].append(tr("gw_xray.warn.ru_open"))
        if os.path.exists(gsys.unit_path(dns.UNIT)):
            try:
                res["dns"] = dns.apply(st, runner, via_pool=xray.dns_via_pool(st, pool),
                                       direct=exits.direct_needed(st, (dec or {}).get("policy")))
                if dns.ru_error(res["dns"]):            # 3.3.7.25: said, never raised (its people keep kaskad-dns)
                    res["warnings"].append(tr("rules.apply.dns", error=dns.ru_error(res["dns"])))
            except KaskadError as e:
                res["warnings"].append(tr("rules.apply.dns", error=e))
            try:
                net.sync_dnsru_gate(runner, st, res.get("dns"))
            except KaskadError:
                pass
        priority.write_schedule_sig(priority.schedule_sig(st))
        return res


def apply(runner=None, probe=False, lock_timeout=APPLY_LOCK_TIMEOUT):
    """Apply active rules & scheduled priority rules into running ``nftables`` / ``xray`` / ``dnsmasq``."""
    return apply_system(runner=runner, lock_timeout=lock_timeout)


def load(runner=None, force=False, lock_timeout=APPLY_LOCK_TIMEOUT):
    """``kaskadctl rules load [--force]`` (kaskad-gw-rules-load.timer): the networks of Russia into gw_ru when the
    table does not hold the stored lists (``rules.apply.ensure_kernel``; a pause after a failure unless ``force``).
    Returns its result with "ok" (False only when a load was tried and failed)."""
    runner = _runner(runner)
    with state.locked(timeout=lock_timeout):
        st = state.load()
        if not model.enabled(st) or st.get("engine") != "nft":
            return {"ok": True, "action": "off"}
        res = rapply.ensure_kernel(runner, st, force=force)
    res["ok"] = res["action"] != "failed"
    return res


# ── the model: profiles and switches ───────────────────────────────────────

def _change(runner, mutate, rf=None):
    from ..gw import ops as gops
    return gops._change(_runner(runner), mutate, rf=rf)


def rules_ver(st):
    """``ver`` of the form «Правила» (SPEC-stage1-exits §7.9 «Версия объекта»): 12 hex of sha1 of the canonical JSON
    of its object — the profile of the node as it acts (``model.rules_conf``). The switches, the profiles of people and
    devices and the tick ⚠РФ are not in it."""
    return _ver_of(model.rules_conf(st)["default"])


def _ver_of(default):
    import hashlib
    obj = {"default": default}
    return hashlib.sha1(json.dumps(obj, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()[:12]


def rf_of(confirm=False, via="cli", who=None, lang=None, orgs=None, must_show=False):
    """``rf`` of a caller: None without the tick. ``orgs`` — the organisations of the block the person SAW (None — the
    caller does not know); ``must_show`` — a surface that has to say them (MCP, the wizard: SEC-s1-r67 №1): without
    ``orgs`` the tick is refused with the block, so a consent never covers an organisation nobody was shown."""
    if not confirm:
        return None
    return {"confirm": True, "via": via, "who": who, "lang": lang, "orgs": orgs, "must_show": bool(must_show)}


def set_default(runner, profile, rf=None, ver=None):
    """The profile of the node (devices and users with ``inherit``): ru_direct | all_exit. ``ver`` — the version the
    form read (``status()["ver"]``): another one now — KaskadError CONFLICT ``object_changed``, nothing written."""
    model.parse_profile(profile, allow_inherit=False)

    def mutate(new, sec):
        if ver is not None and str(ver) != rules_ver(new):
            raise KaskadError(tr("rules.ver_changed"), code=CONFLICT,
                              data={"code": "object_changed", "ver": rules_ver(new)})
        return model.set_rules_conf(new, default=profile)
    conf, res = _change(runner, mutate, rf=rf)
    util.log_action("RULES default: %s" % conf["default"])
    return {"ok": True, "rules": conf, "apply": res, "ver": _ver_of(conf["default"])}


TARGETS = ("user", "device")


def _yes_no(v):
    return tr("rules.common.yes") if v else tr("rules.common.no")


def set_profile(runner, target, ref, profile, rf=None):
    """The profile of a user or a device: inherit | all_exit | ru_direct (``rf`` — the tick ⚠РФ, see the module)."""
    if target not in TARGETS:
        raise KaskadError(tr("rules.profile_target", target=repr(target), kinds="user|device"), code=USAGE)
    model.parse_profile(profile)

    def mutate(new, sec):
        obj = model.get_user(new, ref) if target == "user" else model.get_device(new, ref)
        model.set_profile(obj, profile)
        return dict(obj)
    obj, res = _change(runner, mutate, rf=rf)
    util.log_action("RULES profile: %s %s (%s) -> %s" % (target, obj.get("name"), obj.get("id"), profile))
    return {"ok": True, "target": target, "id": obj.get("id"), "name": obj.get("name"), "profile": profile,
            "apply": res}


def ru_ver(value):
    """``ver`` of the own «Российские сайты» of a person or a device (REV-3310 П1; SE §7.9 «Версия объекта»): 12 hex
    of sha1 of {"ru_via": <the own value, ``inherit`` when none>} — ``status()`` gives it in every row (``ru_ver``),
    an item of ``set_ru_via_many`` sends it back; another one under the lock — 409 ``object_changed``."""
    import hashlib
    obj = {"ru_via": value if isinstance(value, str) and value else model.RU_VIA_INHERIT}
    return hashlib.sha1(json.dumps(obj, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()[:12]


def _ru_via_items(items):
    """The form of ``items`` of ``set_ru_via_many``: [{"user"|"device": ref, "via": value, "ver"?: ru_ver}] ->
    [(target, ref, via, ver|None)]."""
    if not isinstance(items, list) or not items:
        raise KaskadError(tr("rules.ru_via_items"), code=USAGE)
    out = []
    for it in items:
        keys = [t for t in TARGETS if isinstance(it, dict) and it.get(t) not in (None, "")]
        if len(keys) != 1 or "via" not in it:
            raise KaskadError(tr("rules.ru_via_items"), code=USAGE)
        ver = it.get("ver")
        out.append((keys[0], str(it[keys[0]]), it["via"], None if ver in (None, "") else str(ver)))
    return out


def set_ru_via_many(runner, items):
    """«Российские сайты» of several people and devices in ONE write (the dialog «Выбрать людей», SPEC-groups §8.2):
    ``items`` = [{"user"|"device": ref, "via": inherit|direct|<gid>}] (``model.parse_ru_via`` — a Russian group of the
    policy). All or nothing: one refusal — nothing is written. ``ru_via`` asks no consent ⚠РФ and gives none (no
    ``rf``: ``rfgate.check`` sees no new «Россия напрямую»). An item with ``ver`` (``ru_ver`` of the value the page
    read; REV-3310 П1) is compared under the lock BEFORE anything is written: the person or the device was changed
    meanwhile (another tab, the scheme, the bot, the CLI) — KaskadError CONFLICT ``object_changed`` with its id and the
    ``ver`` now, nothing written (two tabs never overwrite each other's choice silently; other rows of a tab are not
    refused for a change of somebody else). -> {"ok", "changed", "items", "apply"}."""
    rows = _ru_via_items(items)

    def mutate(new, sec):
        for target, ref, via, ver in rows:
            if ver is None:
                continue
            obj = model.get_user(new, ref) if target == "user" else model.get_device(new, ref)
            cur = ru_ver(obj.get("ru_via"))
            if ver != cur:
                raise KaskadError(tr("rules.ru_via_changed", name=obj.get("name") or obj.get("id")), code=CONFLICT,
                                  data={"code": "object_changed", "target": target, "id": obj.get("id"), "ver": cur})
        done, first = [], {}
        for target, ref, via, _ver in rows:
            obj = model.get_user(new, ref) if target == "user" else model.get_device(new, ref)
            first.setdefault((target, obj.get("id")), obj.get("ru_via") or model.RU_VIA_INHERIT)
            got = model.set_ru_via(new, obj, via)
            done.append({"target": target, "id": obj.get("id"), "name": obj.get("name"), "ru_via": got})
        last = dict(((r["target"], r["id"]), i) for i, r in enumerate(done))
        for i, r in enumerate(done):        # REV-s1-q1 №3: the same one twice — changed once, by what stays written
            r["changed"] = last[(r["target"], r["id"])] == i and r["ru_via"] != first[(r["target"], r["id"])]
        return done
    done, res = _change(runner, mutate)
    for r in done:
        if r["changed"]:
            util.log_action("RULES ru_via: %s %s (%s) -> %s" % (r["target"], r["name"], r["id"], r["ru_via"]))
    return {"ok": True, "changed": sum(1 for r in done if r["changed"]), "items": done, "apply": res}


def set_ru_via(runner, target, ref, via):
    """«Российские сайты» of a person or a device: inherit | direct | <gid> of a Russian group (``set_ru_via_many``
    with one item). -> {"ok", "target", "id", "name", "ru_via", "changed", "apply"}."""
    if target not in TARGETS:
        raise KaskadError(tr("rules.ru_via_target", target=repr(target), kinds="user|device"), code=USAGE)
    out = set_ru_via_many(runner, [{target: ref, "via": via}])
    return dict(out["items"][0], ok=True, apply=out["apply"])


def consent(runner, rf):
    """«Подтвердить» ⚠РФ (modes legacy, need, uncovered — §3.3, §6): the consent alone, no rule changes. Without
    ``ru_direct`` chosen anywhere there is nothing to confirm (nothing written). -> {"ok", "granted", "rf"}."""
    if not (rf or {}).get("confirm"):
        rfgate.refuse_need(rfgate.block_orgs(), (rf or {}).get("lang"))
    got = {}

    def mutate(new, sec):
        got["selected"] = rfgate.selected(new)
        prio_orgs = []
        for it in priority.stored_priority_items(new):
            if it["enabled"] and it["action"] != "block" and not it["builtin"]:
                det = priority.source_details(new, it["source"])
                prio_orgs.extend(det["rf_orgs"])
        if prio_orgs:
            priority.enforce_priority_rf_gate(state.load(), new, prio_orgs, rf=rf)
            cur_lists = custom.stored_lists(new)
            if cur_lists:
                for rec in cur_lists:
                    unc = (
                        priority.uncovered_rf_orgs(new, rec["rf_orgs"])
                        if priority.list_has_active_nonblock_rule(new, rec["id"])
                        else []
                    )
                    rec["rf_pending_orgs"] = unc
                    rec["rf_pending"] = bool(unc)
                new.setdefault("gateway", {})[custom.STATE_KEY] = cur_lists
            got["prio_granted"] = True
        return None
    _, res = _change(runner, mutate, rf=rf)
    st = state.load()
    return {"ok": True, "granted": bool(got.get("selected") or got.get("prio_granted")), "rf": rfgate.state(st),
            "apply": res}


def set_blocks(runner, ads=None, torrent=None):
    """The switches: ``ads`` — category-ads + win-spy, ``torrent`` — torrent trackers (None — unchanged)."""
    if ads is None and torrent is None:
        raise KaskadError(tr("rules.blocks_nothing"), code=USAGE)

    def mutate(new, sec):
        conf = model.set_rules_conf(new, block_ads=ads, block_torrent=torrent)
        box = new["gateway"].get(priority.PRIORITY_KEY)
        if isinstance(box, dict):
            rem = _removed_list(box)
            if ads and "ads" in rem:
                rem = [rid for rid in rem if rid != "ads"]
                box[priority.REMOVED_KEY] = rem
            if torrent and "torrent" in rem:
                rem = [rid for rid in rem if rid != "torrent"]
                box[priority.REMOVED_KEY] = rem
            if isinstance(box.get("items"), list) or ads or torrent:
                # Persist restored built-ins and hoist enabled torrent if needed so a later switch-off only disables it.
                box["items"] = priority.stored_priority_items(new)
        return conf
    conf, res = _change(runner, mutate)
    priority.write_schedule_sig(priority.schedule_sig(state.load()))
    with util.journal_lang():
        util.log_action(tr("rules.log.block", ads=_yes_no(conf["block_ads"]), torrent=_yes_no(conf["block_torrent"])))
    return {"ok": True, "rules": conf, "apply": res}


# ── status ─────────────────────────────────────────────────────────────────

def _dns_features(runner):
    from ..gw import dns
    if runner is None:
        f = dns.saved_features()
        return {"nftset": f.get("nftset"), "version": f.get("version")}
    f = dns.features(runner)
    ver = f.get("version")
    return {"nftset": f.get("nftset"), "version": ".".join(str(x) for x in ver) if ver else None}


def status(st=None, runner=None):
    """What the rules are now — for ``rules status``, ``gw status`` and the panel. Read-only; without ``runner`` it
    runs no command (dnsmasq's abilities come from what the last apply saved)."""
    st = state.load() if st is None else st
    cur = store.load(store.CURRENT)
    v = store.active()
    conf = model.rules_conf(st)
    k = rapply.kernel_meta(v)
    dp = rapply.profile(st, {}, k["ready"])         # the default: a device of nobody, with no choice of its own (R2)
    doc = {"ok": True, "ready": k["ready"], "default": conf["default"], "ver": rules_ver(st),
           "default_applied": dp["applied"], "default_why": dp["why"],
           "rf": rfgate.state(st, v),
           "block_ads": conf["block_ads"], "block_torrent": conf["block_torrent"], "lists": None, "groups": None,
           "last": last_status(), "attribution": attribution(),
           "sources": [s["url"] for s in source.SOURCES["geoip"] + source.SOURCES["geosite"]]}
    if v is not None:
        doc["lists"] = {"version": v.id, "label": label(v), "created": v.meta.get("created"),
                        "geoip": v.meta.get("geoip"), "text": v.meta.get("text"), "geosite": v.meta.get("geosite"),
                        "kernel": v.meta.get("kernel"), "domains": v.meta.get("domains"),
                        "fallback": cur is None or cur.path != v.path}
        g = rapply.groups(st, v)
        if g is not None:
            doc["groups"] = {"block": len(g["block"]), "force": len(g["force"]), "direct": len(g["direct"]),
                             "missing": g["missing"]}
    devices = []
    for d in model.devices(st):
        p = rapply.profile(st, d, k["ready"])
        devices.append({"id": d.get("id"), "name": d.get("name"), "user": d.get("user"),
                        "rules": d.get("rules") or "inherit", "profile": p["profile"], "from": p["from"],
                        "applied": p["applied"], "active": model.device_active(st, d)})
        devices[-1].update(_ru_view(st, d, k["ready"]))
    users = [{"id": u.get("id"), "name": u.get("name"), "rules": u.get("rules") or "inherit"} for u in model.users(st)]
    for u in users:
        u.update(_ru_view(st, {"user": u["id"]}))
    doc["devices"] = devices
    doc["users"] = users
    doc["ru_groups"] = _ru_groups(st, devices, users)
    doc["ru_direct"] = sum(1 for d in devices if d["applied"] == "ru_direct" and d["active"])
    doc["dns"] = _dns_features(runner)
    doc["table"] = _table_status(runner)
    doc["doh"] = priority.doh_status(st, v)
    doc["custom_lists"] = custom.view_lists(st, include_entries=False)
    doc["priority"] = priority.view_priority(st, v)
    if runner is not None:
        from . import timer
        ts = timer.status(runner)
        doc["timer"] = ts["timer"]
        doc["load_timer"] = ts["load_timer"]
    return doc


def _ru_view(st, obj, ready=None):
    """The fields «Российские сайты» of a row of ``status()`` (T15 Q1): ``ru_via`` — the own value (``inherit`` when
    none), ``ru`` — ``model.ru_via_of`` (for a person: what a device of theirs without its own value gets), and for a
    device ``ru_applies`` — whether «Россия напрямую» acts for it at all (``rules.apply.device_rd``); without it the
    choice is kept and does nothing (SPEC-groups §2.5)."""
    own = obj.get("ru_via") if "id" in obj else (model.find_user(st, obj.get("user")) or {}).get("ru_via")
    out = {"ru_via": own if own is not None else model.RU_VIA_INHERIT, "ru": model.ru_via_of(st, obj),
           "ru_ver": ru_ver(own)}
    if "id" in obj:
        out["ru_applies"] = rapply.device_rd(st, obj, ready)
    return out


def _ru_groups(st, devices, users):
    """The Russian groups of the policy for the line «Российские сайты» (§8.2): [{"id", "name", "label", "users" — the
    people who chose it themselves, "devices" — the devices it resolves to, "applies" — of them, where it acts}]."""
    from ..gw import policy
    out = []
    for grp in (policy.stored(st) or {}).get("groups") or []:
        if not isinstance(grp, dict) or grp.get("role", "abroad") != "ru" or not grp.get("id"):
            continue
        gid = grp["id"]
        out.append({"id": gid, "name": grp.get("name", ""), "label": policy.label(grp),
                    "users": [u["id"] for u in users if u["ru"]["via"] == gid and u["ru"]["from"] == "user"],
                    "devices": [d["id"] for d in devices if d["ru"]["via"] == gid],
                    "applies": [d["id"] for d in devices if d["ru"]["via"] == gid and d["ru_applies"]]})
    return out


def _table_status(runner):
    """Are the networks of Russia in the table: {"loaded": True | False | None (unknown), "wanted": version, "state":
    what the last load did}. With ``runner`` gw_ru_ver is read (``nft -j list set``, small); without — from the state
    file of the last load (the panel runs no command)."""
    from ..gw import net
    wanted = net.ru_wanted()
    lstate = rapply.load_state()
    have = None
    if runner is not None:
        try:
            have = net.read_ru_version(runner)
        except KaskadError:
            have = None
    elif lstate.get("ver") == wanted:
        have = wanted if lstate.get("ok") else -1
    loaded = None if have is None else (have == wanted and bool(wanted))
    return {"loaded": loaded, "wanted": wanted, "state": lstate}


def table_text(t):
    """«загружены» / «НЕ загружены (ошибка; снова в 12:30)» / «неизвестно» of ``status()["table"]``."""
    if t.get("loaded"):
        return tr("rules.table.loaded")
    s = t.get("state") or {}
    if t.get("loaded") is False and s.get("ver") == t.get("wanted") and not s.get("ok") and s.get("error"):
        nxt = s.get("next")
        return tr("rules.table.failed", error=s["error"],
                  next=tr("rules.table.again", at=time.strftime("%H:%M", time.localtime(nxt)))
                  if isinstance(nxt, (int, float)) else "")
    if t.get("loaded") is False:
        return tr("rules.table.not_loaded")
    return tr("rules.common.unknown")


def summary(doc):
    """One line for ``gw status``."""
    if not doc.get("lists"):
        return tr("rules.summary.no_lists")
    lst = doc["lists"]
    k = lst.get("kernel") or {}
    parts = [tr("rules.summary.lists", label=lst["label"]),
             tr("rules.summary.nets", cidrs=k.get("cidrs", "—"), ranges=k.get("ranges", "—"))]
    parts.append(tr("rules.summary.table", state=table_text(doc.get("table") or {})))
    g = doc.get("groups")
    if g:
        parts.append(tr("rules.summary.groups", direct=g["direct"], force=g["force"], block=g["block"]))
    nftset = (doc.get("dns") or {}).get("nftset")
    parts.append(tr("rules.summary.nftset", state=tr("rules.summary.nftset_yes") if nftset else (
        tr("rules.summary.nftset_no") if nftset is False else tr("rules.common.unknown"))))
    parts.append(tr("rules.summary.default", profile=tr("rules.profile.ru_direct")
                    if doc["default_applied"] == "ru_direct" else tr("rules.profile.all_exit")))
    if (doc.get("rf") or {}).get("mode") in ("legacy", "need"):
        parts.append(tr("rules.summary.rf_" + doc["rf"]["mode"]))
    if lst.get("fallback"):
        parts.append(tr("rules.summary.fallback"))
    return "; ".join(parts)


# ── Wave 2 Stream 2A: Priority Rules, Dry-Run, Custom Lists & DoH/DoT ─────

_UNSET = object()


def get_priority(st=None):
    st = state.load() if st is None else st
    return priority.view_priority(st)


def reorder_priority(runner, order, ver=None, rf=None):
    """Reorder top-down priority rules (``PUT /api/rules/priority`` or ``/api/rules/order``)."""
    if not isinstance(order, list) or not order or not all(isinstance(x, str) for x in order):
        raise KaskadError(tr("rules.priority.bad_order"), code=USAGE)
    if len(set(order)) != len(order):
        raise KaskadError(tr("rules.priority.bad_order"), code=USAGE)

    def mutate(new, sec):
        old_st = state.load()
        if ver is not None and str(ver) != priority.priority_ver(new):
            raise KaskadError(tr("rules.ver_changed"), code=CONFLICT,
                              data={"code": "object_changed", "ver": priority.priority_ver(new)})
        cur_items = priority.stored_priority_items(new)
        by_id = dict((it["id"], it) for it in cur_items)
        if set(order) != set(by_id):
            raise KaskadError(tr("rules.priority.bad_order"), code=USAGE)
        reordered = [copy.deepcopy(by_id[rid]) for rid in order]

        needed_orgs = []
        need_direct_gate = False
        seen_ru_direct = False
        for it in reordered:
            if not it["enabled"] or it["action"] == "block":
                continue
            det = priority.source_details(new, it["source"])
            if not it["builtin"] and det["rf_orgs"]:
                needed_orgs.extend(det["rf_orgs"])
            if it["action"] == "direct":
                if not it["builtin"] or it["who"] != "all":
                    need_direct_gate = True
                if it["id"] == "ru" or it["source"] in ("geoip:ru", "category:category-ru") or det["rf_orgs"] or not it["builtin"]:
                    seen_ru_direct = True
            if it["id"] == "force" and seen_ru_direct:
                need_direct_gate = True
                needed_orgs.extend(det["rf_orgs"])

        if needed_orgs or need_direct_gate:
            priority.enforce_priority_rf_gate(old_st, new, needed_orgs, rf=rf,
                                              require_direct_gate=need_direct_gate)

        if not priority.torrent_order_valid(reordered):
            raise KaskadError(tr("rules.priority.bad_order"), code=USAGE)

        pbox = new.setdefault("gateway", {}).setdefault(priority.PRIORITY_KEY, {})
        pbox["items"] = reordered
        return reordered

    import copy
    done, res = _change(runner, mutate)
    util.log_action("RULES priority: order=%s" % ",".join(it["id"] for it in done))
    st_now = state.load()
    priority.write_schedule_sig(priority.schedule_sig(st_now))
    return {"ok": True, "priority": priority.view_priority(st_now), "ver": priority.priority_ver(st_now), "apply": res}


def add_priority_item(runner, name, source_val, action, who="all", enabled=True, position=None, rf=None,
                      schedule=_UNSET):
    """Add a new custom priority rule (``POST /api/rules/priority/items``). Adding ``source='builtin:torrent'`` restores
    or updates the built-in ``id='torrent'`` item instead of creating an orphan domain-only ``pr-<hex>`` rule."""
    src_raw = str(source_val or "").strip() if isinstance(source_val, str) else ""
    is_builtin_torrent = (src_raw == "builtin:torrent")
    clean_nm = state.clean_name(name if isinstance(name, str) else "")
    if not is_builtin_torrent:
        if not clean_nm or len(clean_nm) > priority.MAX_RULE_NAME:
            raise KaskadError(tr("rules.priority.bad_name", max=priority.MAX_RULE_NAME), code=USAGE)
    elif len(clean_nm) > priority.MAX_RULE_NAME:
        raise KaskadError(tr("rules.priority.bad_name", max=priority.MAX_RULE_NAME), code=USAGE)
    if not isinstance(enabled, bool):
        raise KaskadError(tr("rules.panel.bool", field="enabled"), code=USAGE)
    clean_sched = priority.validate_schedule(schedule) if schedule is not _UNSET else None

    def mutate(new, sec):
        import copy
        old_st = state.load()
        cur_items = [copy.deepcopy(x) for x in priority.stored_priority_items(new)]
        if is_builtin_torrent:
            act_chk = "block" if action in (None, "") else priority.validate_action(new, action)
            who_chk = "all" if who in (None, "") else priority.validate_who(new, who)
            if act_chk != "block" or who_chk != "all":
                raise KaskadError(tr("rules.priority.builtin_fixed"), code=USAGE)
            target_item = next((x for x in cur_items if x["id"] == "torrent"), None)
            if target_item is None:
                target_item = priority.default_builtin_item(new, "torrent")
                cur_items.insert(_builtin_slot(cur_items, "torrent", enabled=bool(enabled)), target_item)
            target_item["enabled"] = bool(enabled)
            if schedule is not _UNSET:
                target_item["schedule"] = clean_sched
            if isinstance(position, int) and 0 <= position < len(cur_items):
                cur_idx = next(i for i, x in enumerate(cur_items) if x["id"] == "torrent")
                cur_items.insert(position, cur_items.pop(cur_idx))
                if not priority.torrent_order_valid(cur_items):
                    raise KaskadError(tr("rules.priority.bad_order"), code=USAGE)
            else:
                priority.hoist_enabled_torrent(cur_items)
            model.set_rules_conf(new, block_torrent=bool(enabled))
            pbox = new.setdefault("gateway", {}).setdefault(priority.PRIORITY_KEY, {})
            pbox["items"] = cur_items
            pbox[priority.REMOVED_KEY] = [x for x in _removed_list(pbox) if x != "torrent"]
            return dict(target_item)

        if len(cur_items) >= priority.MAX_PRIORITY_RULES:
            raise KaskadError(tr("rules.priority.too_many", max=priority.MAX_PRIORITY_RULES), code=USAGE)
        src_ok = priority.validate_source(new, source_val)
        act_ok = priority.validate_action(new, action)
        who_ok = priority.validate_who(new, who)

        det = priority.source_details(new, src_ok)
        req_direct = (act_ok == "direct" or src_ok == "geoip:ru")
        if enabled and act_ok != "block" and (det["rf_orgs"] or req_direct):
            priority.enforce_priority_rf_gate(old_st, new, det["rf_orgs"], rf=rf,
                                              require_direct_gate=req_direct)

        existing_ids = set(x["id"] for x in cur_items)
        rid = None
        for _ in range(32):
            cand = "pr-" + os.urandom(4).hex()
            if cand not in existing_ids:
                rid = cand
                break
        if not rid:
            raise KaskadError("priority rule id collision")

        rec = {
            "id": rid,
            "builtin": False,
            "name": clean_nm,
            "enabled": bool(enabled),
            "source": src_ok,
            "action": act_ok,
            "who": who_ok,
            "schedule": clean_sched,
        }
        if isinstance(position, int) and 0 <= position <= len(cur_items):
            cur_items.insert(position, rec)
        elif cur_items and cur_items[-1]["id"] == "ru":
            cur_items.insert(len(cur_items) - 1, rec)
        else:
            cur_items.append(rec)
        priority.hoist_enabled_torrent(cur_items)
        pbox = new.setdefault("gateway", {}).setdefault(priority.PRIORITY_KEY, {})
        pbox["items"] = cur_items
        return rec

    rec, res = _change(runner, mutate)
    util.log_action("RULES priority add: %s (%s -> %s)" % (rec["id"], rec["source"], rec["action"]))
    st_now = state.load()
    priority.write_schedule_sig(priority.schedule_sig(st_now))
    view = priority.view_priority(st_now)
    created = next((r for r in view["items"] if r["id"] == rec["id"]), rec)
    return {"ok": True, "item": created, "priority": view, "ver": view["ver"], "apply": res}


def update_priority_item(runner, item_id, name=None, source_val=None, action=None, who=None, enabled=None, rf=None,
                         schedule=_UNSET):
    """Toggle or edit a priority rule (``PUT /api/rules/priority/items`` or ``/items/<id>``)."""
    if not isinstance(item_id, str) or not priority._RULE_ID.match(item_id):
        raise KaskadError(tr("rules.priority.not_found", id=repr(item_id)), code=USAGE)
    if enabled is not None and not isinstance(enabled, bool):
        raise KaskadError(tr("rules.panel.bool", field="enabled"), code=USAGE)
    clean_sched = priority.validate_schedule(schedule) if schedule is not _UNSET else _UNSET

    def mutate(new, sec):
        import copy
        old_st = state.load()
        cur_items = [copy.deepcopy(x) for x in priority.stored_priority_items(new)]
        target_item = next((x for x in cur_items if x["id"] == item_id), None)
        restored = target_item is None and item_id in priority.removed_builtins(new)
        if restored:                                    # a deleted built-in back from the presets, original settings
            target_item = priority.default_builtin_item(new, item_id)
            ins_en = bool(enabled) if enabled is not None else True
            cur_items.insert(_builtin_slot(cur_items, item_id, enabled=ins_en), target_item)
        if target_item is None:
            raise KaskadError(tr("rules.priority.not_found", id=item_id), data={"not_found": True})

        if target_item["builtin"]:
            if source_val is not None and source_val != target_item["source"]:
                raise KaskadError(tr("rules.priority.builtin_fixed"), code=USAGE)
            if who is not None and who != "all":
                raise KaskadError(tr("rules.priority.builtin_fixed"), code=USAGE)
            if item_id in ("ads", "torrent") and action is not None and action != "block":
                raise KaskadError(tr("rules.priority.builtin_fixed"), code=USAGE)
            if item_id == "ru" and action is not None and action != "direct":
                raise KaskadError(tr("rules.priority.builtin_fixed"), code=USAGE)
            if item_id == "force" and action is not None:
                act_chk = priority.validate_action(new, action)
                if act_chk == "direct":
                    raise KaskadError(tr("rules.priority.builtin_fixed"), code=USAGE)
                target_item["action"] = act_chk
            if enabled is not None:
                target_item["enabled"] = bool(enabled)
            if enabled is not None or restored:
                if item_id == "ads":
                    model.set_rules_conf(new, block_ads=bool(target_item["enabled"]))
                elif item_id == "torrent":
                    model.set_rules_conf(new, block_torrent=bool(target_item["enabled"]))
        else:
            if name is not None:
                clean_nm = state.clean_name(name if isinstance(name, str) else "")
                if not clean_nm or len(clean_nm) > priority.MAX_RULE_NAME:
                    raise KaskadError(tr("rules.priority.bad_name", max=priority.MAX_RULE_NAME), code=USAGE)
                target_item["name"] = clean_nm
            if source_val is not None:
                src_chk = priority.validate_source(new, source_val)
                if src_chk == "builtin:torrent":
                    raise KaskadError(tr("rules.priority.builtin_fixed"), code=USAGE)
                target_item["source"] = src_chk
            if action is not None:
                target_item["action"] = priority.validate_action(new, action)
            if who is not None:
                target_item["who"] = priority.validate_who(new, who)
            if enabled is not None:
                target_item["enabled"] = bool(enabled)
        # The list can send just the toggle. Check the target only on enable.
        if action is None and enabled is True and target_item["action"].startswith("exit:"):
            priority.validate_action(new, target_item["action"])
        if clean_sched is not _UNSET:
            target_item["schedule"] = clean_sched
        priority.hoist_enabled_torrent(cur_items)

        det = priority.source_details(new, target_item["source"])
        req_direct = (
            target_item["action"] == "direct"
            or target_item["id"] == "ru"
            or target_item["source"] == "geoip:ru"
        )
        if target_item["enabled"] and target_item["action"] != "block" and (
            (not target_item["builtin"] and det["rf_orgs"])
            or req_direct
        ):
            priority.enforce_priority_rf_gate(
                old_st, new, det["rf_orgs"], rf=rf,
                require_direct_gate=req_direct,
            )
        pbox = new.setdefault("gateway", {}).setdefault(priority.PRIORITY_KEY, {})
        pbox["items"] = cur_items
        if item_id == "force" and enabled is False:
            _check_force_removal(old_st, new, rf)
        if restored:
            pbox[priority.REMOVED_KEY] = [x for x in _removed_list(pbox) if x != item_id]
        return dict(target_item)

    updated, res = _change(runner, mutate)
    util.log_action("RULES priority update: %s enabled=%s action=%s" % (
        updated["id"], updated["enabled"], updated["action"]))
    st_now = state.load()
    priority.write_schedule_sig(priority.schedule_sig(st_now))
    view = priority.view_priority(st_now)
    row = next((r for r in view["items"] if r["id"] == updated["id"]), updated)
    return {"ok": True, "item": row, "priority": view, "ver": view["ver"], "apply": res}


def _check_force_removal(old_st, new, rf):
    # Removing FORCE can expose a direct rule even before ru_direct is active.
    # Check the proposed order so a confirmation can cover the exact same
    # change the gateway checks when saving, including on the second request.
    if rapply.ru_ok(new) or rfgate.need(old_st, new):
        det = priority.source_details(new, "builtin:force")
        priority.enforce_priority_rf_gate(old_st, new, det["rf_orgs"], rf=rf, require_direct_gate=True)


def _removed_list(pbox):
    got = pbox.get(priority.REMOVED_KEY)
    return [x for x in got if x in priority.CORE_BUILTIN_IDS] if isinstance(got, list) else []


def _builtin_slot(items, rid, enabled=True):
    """Where a restored built-in goes: ``ads`` on top, ``torrent`` in the block prefix, ``force`` above ``ru``."""
    return priority.builtin_slot(items, rid, enabled=enabled)


def delete_priority_item(runner, item_id, rf=None):
    """Delete a priority rule (``DELETE /api/rules/priority/items`` or ``/items/<id>``). A core built-in (``ads``,
    ``torrent``, ``force``, ``ru``) leaves the list too and is kept in ``rules_priority.removed`` — never appended back
    by itself; the preset of «Добавить правило» returns it (``update_priority_item``). Deleting ``force`` on a node with
    «Россия напрямую» asks the ⚠РФ consent as turning it off does."""
    if not isinstance(item_id, str) or not priority._RULE_ID.match(item_id):
        raise KaskadError(tr("rules.priority.not_found", id=repr(item_id)), code=USAGE)

    def mutate(new, sec):
        import copy
        old_st = state.load()
        cur_items = [copy.deepcopy(x) for x in priority.stored_priority_items(new)]
        if not any(x["id"] == item_id for x in cur_items):
            raise KaskadError(tr("rules.priority.not_found", id=item_id), data={"not_found": True})
        cur_items = [x for x in cur_items if x["id"] != item_id]
        pbox = new.setdefault("gateway", {}).setdefault(priority.PRIORITY_KEY, {})
        pbox["items"] = cur_items
        if item_id in priority.CORE_BUILTIN_IDS:
            pbox[priority.REMOVED_KEY] = [x for x in _removed_list(pbox) if x != item_id] + [item_id]
            if item_id == "ads":
                model.set_rules_conf(new, block_ads=False)
            elif item_id == "torrent":
                model.set_rules_conf(new, block_torrent=False)
            elif item_id == "force":
                _check_force_removal(old_st, new, rf)
        return item_id

    gone_id, res = _change(runner, mutate)
    util.log_action("RULES priority delete: %s" % gone_id)
    st_now = state.load()
    priority.write_schedule_sig(priority.schedule_sig(st_now))
    view = priority.view_priority(st_now)
    return {"ok": True, "deleted": gone_id, "priority": view, "ver": view["ver"], "apply": res}


def dry_run(target, device_id=None, st=None, at_time=None, now_dt=None):
    """Evaluate top-down rules + device route without mutating state (``POST /api/rules/dry-run``)."""
    st = state.load() if st is None else st
    return priority.dry_run(st, target, device_id=device_id, at_time=at_time, now_dt=now_dt)


# ── Custom Domain Lists Operations ─────────────────────────────────────────

def list_custom_lists(st=None, include_entries=False):
    st = state.load() if st is None else st
    return {"ok": True, "items": custom.view_lists(st, include_entries=include_entries)}


def get_custom_list(lid, st=None):
    st = state.load() if st is None else st
    rec = custom.get_list(st, lid, include_entries=True)
    if rec is None:
        raise KaskadError(tr("rules.custom.not_found", id=lid), data={"not_found": True})
    return {"ok": True, "item": rec}


def create_custom_list(runner, name, kind="manual", entries=None, url=None, pin_sha256=None, auto_update=None,
                       resolve=None, opener=None):
    """Create a manual or remote HTTPS custom domain/CIDR list (network fetch happens outside the state lock)."""
    clean_nm = custom.clean_list_name(name)
    prepared = custom.prepare_payload(kind, entries=entries, url=url, pin_sha256=pin_sha256,
                                      resolve=resolve, opener=opener)

    def mutate(new, sec):
        cur = custom.stored_lists(new)
        if len(cur) >= custom.MAX_LISTS:
            raise KaskadError(tr("rules.custom.too_many", max=custom.MAX_LISTS), code=USAGE)
        lid = custom.new_list_id(set(x["id"] for x in cur))
        custom.commit_list_version(lid, prepared["parsed"])
        rec = custom.build_record(lid, clean_nm, prepared, auto_update=auto_update)
        cur.append(rec)
        new.setdefault("gateway", {})[custom.STATE_KEY] = cur
        return rec

    rec, res = _change(runner, mutate)
    util.log_action("RULES custom-list add: %s (%s, %d domains, %d cidrs)" % (
        rec["id"], rec["kind"], rec["domains_count"], rec["cidrs_count"]))
    st_now = state.load()
    return {"ok": True, "item": custom.get_list(st_now, rec["id"], include_entries=True),
            "items": custom.view_lists(st_now), "apply": res}


def update_custom_list(runner, lid, name=None, kind=None, entries=None, url=None, pin_sha256=_UNSET, auto_update=None,
                       resolve=None, opener=None, rf=None):
    """Edit an existing custom list (atomic ``current -> previous`` swap on payload changes). Enforces ``rfgate`` when
    the list is referenced by an enabled non-``block`` priority rule and ``rf_orgs`` entries are present (`S1`)."""
    custom._require_id(lid)
    st_pre = state.load()
    existing = next((x for x in custom.stored_lists(st_pre) if x["id"] == lid), None)
    if existing is None:
        raise KaskadError(tr("rules.custom.not_found", id=lid), data={"not_found": True})

    raw_kind = existing["kind"] if kind is None else ("remote" if kind == "https" else kind)
    eff_kind = raw_kind
    if eff_kind not in ("manual", "remote"):
        raise KaskadError(tr("rules.custom.bad_kind"), code=USAGE)
    eff_pin = existing["pin_sha256"] if pin_sha256 is _UNSET else custom.normalize_pin_sha256(pin_sha256)
    clean_nm = existing["name"] if name is None else custom.clean_list_name(name)

    payload_changed = (
        (kind is not None and eff_kind != existing["kind"])
        or entries is not None
        or (url is not None and url.strip() != (existing["url"] or ""))
        or (pin_sha256 is not _UNSET and eff_pin != existing["pin_sha256"])
    )
    prepared = None
    if payload_changed:
        if eff_kind == "manual":
            cur_data = custom.load_list_data(lid)
            eff_entries = entries if entries is not None else (cur_data["raw"] if cur_data else "")
            prepared = custom.prepare_payload("manual", entries=eff_entries, pin_sha256=eff_pin)
        else:
            eff_url = url if url is not None else existing["url"]
            prepared = custom.prepare_payload("remote", url=eff_url, pin_sha256=eff_pin,
                                              resolve=resolve, opener=opener)

    def mutate(new, sec):
        old_st = state.load()
        cur = custom.stored_lists(new)
        idx = next((i for i, x in enumerate(cur) if x["id"] == lid), None)
        if idx is None:
            raise KaskadError(tr("rules.custom.not_found", id=lid), data={"not_found": True})
        eff_orgs = prepared["parsed"]["rf_orgs"] if prepared is not None else cur[idx]["rf_orgs"]
        active_nonblock = priority.list_has_active_nonblock_rule(new, lid)
        active_direct = priority.list_has_active_direct_rule(new, lid)
        if active_direct or (eff_orgs and (active_nonblock or (rf and rf.get("confirm")))):
            priority.enforce_priority_rf_gate(old_st, new, eff_orgs, rf=rf, require_direct_gate=active_direct)
        uncov = priority.uncovered_rf_orgs(new, eff_orgs) if active_nonblock else []
        if prepared is not None:
            custom.commit_list_version(lid, prepared["parsed"])
            rec = custom.build_record(
                lid, clean_nm, prepared,
                auto_update=cur[idx]["auto_update"] if auto_update is None else auto_update,
                rf_pending=bool(uncov),
                rf_pending_orgs=uncov,
            )
        else:
            rec = dict(cur[idx])
            rec["name"] = clean_nm
            if auto_update is not None:
                rec["auto_update"] = bool(auto_update)
            rec["rf_pending"] = bool(uncov)
            rec["rf_pending_orgs"] = uncov
            rec["updated_at"] = util.now_iso()
        cur[idx] = rec
        new.setdefault("gateway", {})[custom.STATE_KEY] = cur
        return rec

    rec, res = _change(runner, mutate)
    util.log_action("RULES custom-list update: %s (%s)" % (rec["id"], rec["kind"]))
    st_now = state.load()
    return {"ok": True, "item": custom.get_list(st_now, lid, include_entries=True),
            "items": custom.view_lists(st_now), "apply": res}


def refresh_custom_list(runner, lid, resolve=None, opener=None, rf=None):
    """Refresh a remote HTTPS custom list with SSRF + SHA-256 + syntax verification and atomic ``current -> previous``
    swap. On fetch/validation failure ``current`` remains untouched. When referenced by an enabled non-``block`` rule
    and new unconsented ``rf_orgs`` appear, marks ``rf_pending: True`` and withholds ``rf_orgs`` domains (`S1`)."""
    custom._require_id(lid)
    st_pre = state.load()
    existing = next((x for x in custom.stored_lists(st_pre) if x["id"] == lid), None)
    if existing is None:
        raise KaskadError(tr("rules.custom.not_found", id=lid), data={"not_found": True})

    if existing["kind"] == "manual":
        return {"ok": True, "changed": False, "item": custom.get_list(st_pre, lid, include_entries=True),
                "items": custom.view_lists(st_pre)}

    prepared = custom.prepare_payload("remote", url=existing["url"], pin_sha256=existing["pin_sha256"],
                                      resolve=resolve, opener=opener)
    prev_data = custom.load_list_data(lid)
    prev_sha = (prev_data["meta"].get("payload_sha256") if prev_data else None) or existing.get("sha256")
    changed = prepared["parsed"]["sha256"] != prev_sha

    def mutate(new, sec):
        old_st = state.load()
        cur = custom.stored_lists(new)
        idx = next((i for i, x in enumerate(cur) if x["id"] == lid), None)
        if idx is None:
            raise KaskadError(tr("rules.custom.not_found", id=lid), data={"not_found": True})
        if rf and rf.get("confirm") and prepared["parsed"]["rf_orgs"]:
            priority.enforce_priority_rf_gate(old_st, new, prepared["parsed"]["rf_orgs"], rf=rf)
        uncov = (
            priority.uncovered_rf_orgs(new, prepared["parsed"]["rf_orgs"])
            if priority.list_has_active_nonblock_rule(new, lid)
            else []
        )
        custom.commit_list_version(lid, prepared["parsed"])
        rec = custom.build_record(
            lid,
            cur[idx]["name"],
            prepared,
            auto_update=cur[idx]["auto_update"],
            rf_pending=bool(uncov),
            rf_pending_orgs=uncov,
        )
        cur[idx] = rec
        new.setdefault("gateway", {})[custom.STATE_KEY] = cur
        return rec

    rec, res = _change(runner, mutate)
    util.log_action("RULES custom-list refresh: %s sha256=%s changed=%s rf_pending=%s" % (
        lid, rec["sha256"][:12], changed, rec.get("rf_pending", False)))
    st_now = state.load()
    return {"ok": True, "changed": changed, "rf_pending": bool(rec.get("rf_pending")),
            "item": custom.get_list(st_now, lid, include_entries=True),
            "items": custom.view_lists(st_now), "apply": res}


def delete_custom_list(runner, lid):
    """Delete a custom domain list and remove any custom priority rules referencing it."""
    custom._require_id(lid)

    def mutate(new, sec):
        import copy
        cur = custom.stored_lists(new)
        if not any(x["id"] == lid for x in cur):
            raise KaskadError(tr("rules.custom.not_found", id=lid), data={"not_found": True})
        new.setdefault("gateway", {})[custom.STATE_KEY] = [x for x in cur if x["id"] != lid]
        gw = new.get("gateway") or {}
        if priority.PRIORITY_KEY in gw and isinstance(gw[priority.PRIORITY_KEY], dict):
            pitems = [copy.deepcopy(x) for x in priority.stored_priority_items(new)]
            gw[priority.PRIORITY_KEY]["items"] = [
                x for x in pitems if not (not x["builtin"] and x["source"] == "custom:" + lid)
            ]
        return lid

    gone_id, res = _change(runner, mutate)
    custom.remove_list_store(gone_id)
    util.log_action("RULES custom-list delete: %s" % gone_id)
    st_now = state.load()
    return {"ok": True, "deleted": gone_id, "items": custom.view_lists(st_now), "apply": res}


# ── Public DoH / DoT Control ([q24], Ф3б/Ф6) ───────────────────────────────

def get_doh(st=None):
    st = state.load() if st is None else st
    return priority.doh_status(st)


def set_doh(runner, block_public=None, server_enabled=None):
    """Configure private DNS and the independent public DoH/DoT blocker without touching ``block_ads``, ``rutracker.org``, or custom lists."""
    if block_public is None and server_enabled is None:
        raise KaskadError(tr("rules.doh.nothing"), code=USAGE)

    for key, value in (("block_public", block_public), ("server_enabled", server_enabled)):
        if value is not None and not isinstance(value, bool):
            raise KaskadError(tr("rules.panel.bool", field=key), code=USAGE)
    if server_enabled is True:
        from ..gw import vpn_dns
        vpn_dns.prepare(state.load(), _runner(runner))

    def mutate(new, sec):
        return priority.mutate_doh(new, block_public=block_public, server_enabled=server_enabled)

    conf, res = _change(runner, mutate)
    util.log_action("RULES doh: block_public=%s server_enabled=%s" % (conf["block_public"], conf["server_enabled"]))
    st_now = state.load()
    return {"ok": True, "doh": priority.doh_status(st_now), "apply": res}
