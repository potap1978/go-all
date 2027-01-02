"""3.3.7.17 TrustTunnel, the joint (SPEC-TT §7, §8 «стык»: «откат на двух деревьях»): the side that runs in a tree of
its own — the RELEASED 3.3.7.16 (dev-16) and 3.3.7.15 (5b20118c): ``tests/test_tt_join_rollback.py`` copies this file
into their trees. ``TT_IO`` — the folder of the exchange (``in.json``: the key tt:// and the record TrustTunnel as this
version writes them; ``parser.py`` — the parser 29 of this version), ``TT_OUT`` — the name of the answer.

The fake node of GwCase, then everything 3.3.7.17 leaves of TrustTunnel: the record ``inbounds.tt``, ``access`` of a
device with «tt», ``gateway.tt_down``, its secrets, a mark ``link`` in reissue.json (the form this version writes: in
``why`` only), ``identity.json``, a key tt:// in the pool with its exit, ``sni443.json`` off. Then what the old version
does with it: ``model.validate``, the pool (with its own parser and with the parser 29 left on the disk), ``gw apply``,
the subscription, an issue of another protocol, the marks «Ждут новых настроек», a write of the state (``gw user add``),
the copy (``backup.collect``). Only what 3.3.7.15 has is used. Not a test of this tree: skipped without ``TT_OUT``."""

import json
import os
import unittest

from kaskad import paths, secrets, state, util
from kaskad.gw import exits, model, ops
from tests.gwcase import GwCase

IO = os.environ.get("TT_IO", "")
OUT = os.environ.get("TT_OUT", "")
UID = "u-00000001"
DEV = "d-00000001"
TT_DIR = "/etc/kaskad/gw/tt"


def write(path, text, mode=0o600):
    p = paths.P(path)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", encoding="utf-8") as f:
        f.write(text)
    os.chmod(p, mode)


@unittest.skipUnless(OUT, "only as the side of tests/test_tt_join_rollback.py")
class Side(GwCase):
    def sub(self):
        from kaskad.panel import userpage
        got = userpage.build_sub({"id": UID}, self.w.runner)
        return got[1] if got else None

    def pool_view(self):
        return sorted([e.get("proto") or e.get("kind"), e.get("problem"), "tt://" in str(e.get("outbound") or "")]
                      for e in exits.pool(self.w.runner, roles=exits.ROLES))

    def plain(self):
        """``TT_MODE=plain`` — a node WITHOUT TrustTunnel, in this tree and in the base of the joint (4f629125): what
        the node is made of after ``gw apply`` (nft, xray.json, the units), the subscription, an issue, the status of
        the site, the marks — compared byte for byte by the caller."""
        self.scenario()
        ops._apply(state.load(), secrets.load(), self.w.runner, probe=False)
        from kaskad.gw import xray
        xr = xray.config_path()
        units = sorted(n for n in os.listdir(paths.systemd_dir())) if os.path.isdir(paths.systemd_dir()) else []
        got = ops.issue(self.w.runner, DEV, "wg")
        from kaskad.site import ops as site_ops
        site = site_ops.status(self.w.runner)
        out = {"nft": list(self.w.nft.applied), "xray": open(xr, encoding="utf-8").read() if os.path.exists(xr) else None,
               "units": units, "sub": self.sub(), "issue": json.dumps(got, sort_keys=True, ensure_ascii=False, default=str),
               "site_use": site.get("use"), "pool": self.pool_view(), "kinds": model.installed_kinds(state.load())}
        with open(os.path.join(IO, OUT + ".json"), "w", encoding="utf-8") as f:
            json.dump(out, f, ensure_ascii=False)

    def test_side(self):
        if os.environ.get("TT_MODE") == "plain":
            return self.plain()
        with open(os.path.join(IO, "in.json"), encoding="utf-8") as f:
            doc = json.load(f)
        self.scenario()
        link = doc["link"]
        with open(paths.egress_up(), "a", encoding="utf-8") as f:
            f.write(link + "\n")
        tid = exits.exit_id(link)
        with state.locked():
            st = state.load()
            g = st["gateway"]
            g["inbounds"]["tt"] = doc["record"]
            g["tt_down"] = {"at": 1700000000}
            g["exits"][tid] = {"enabled": True, "name": "Рига TT"}
            d = model.find_device(st, DEV)
            d["access"] = ["wg", "tt"]
            state.save(st)
        secrets.set("dev.%s.tt.password" % DEV, "Tt-pw-rollback-abcdefghijk")
        secrets.set("inbound.tt.self.key", "-----BEGIN PRIVATE KEY-----\nrollback\n-----END PRIVATE KEY-----\n")
        write("/etc/kaskad/gw/reissue.json", doc["reissue"])            # as 3.3.7.17 writes a mark «link»
        write(TT_DIR + "/identity.json", json.dumps({"hostname": "t0123456789.invalid", "on443": False,
                                                    "cert": "self:" + "ab" * 32}))
        write("/etc/kaskad/gw/sni443.json", json.dumps({"on": False}), 0o644)

        out = {"validate": model.validate(state.load()), "installed": model.installed_kinds(state.load())}
        out["pool_own"] = self.pool_view()                             # its own parser (28) on the disk
        with open(os.path.join(IO, "parser.py"), encoding="utf-8") as f:
            write(paths.egress_parser(), f.read())                     # the parser 29 a rollback left there
        out["pool_29"] = self.pool_view()
        ops._apply(state.load(), secrets.load(), self.w.runner, probe=False)
        from kaskad.gw import xray
        xr = xray.config_path()
        text = open(xr, encoding="utf-8").read() if os.path.exists(xr) else ""
        out["xray_tt"] = [w for w in ("gw-tt", "13090", "tt-", "trusttunnel", "tt://") if w in text]
        out["nft_tt"] = [w for w in ("13090", "0x2f1", "kaskad-ttc", "13101") if w in "\n".join(self.w.nft.applied)]
        out["units_tt"] = sorted(c for c in self.w.runner.commands(["systemctl"]) if any("kaskad-gw-tt" in a for a in c))
        body = self.sub()
        out["sub_ok"] = body is not None
        out["sub_tt"] = "tt://" in str(body)
        got = ops.issue(self.w.runner, DEV, "wg")
        out["issue_ok"] = bool(got)
        from kaskad.gw import reissue
        out["reissue_tt"] = sorted(reissue.view(state.load()).get("tt", {}).items()) if hasattr(reissue, "view") \
            else []
        ops.user_add(self.w.runner, "Новый")
        st = state.load()
        out["validate2"] = model.validate(st)
        out["kept"] = {"record": st["gateway"]["inbounds"].get("tt"), "tt_down": st["gateway"].get("tt_down"),
                       "access": (model.find_device(st, DEV) or {}).get("access"),
                       "exit": st["gateway"]["exits"].get(tid)}
        from kaskad import backup
        files = backup.collect(self.w.runner, backup.PARTS, st)
        copy = json.loads(files[backup.F_STATE])
        out["export_tt"] = copy["gateway"]["inbounds"].get("tt") == doc["record"]
        out["export_secret"] = any("Tt-pw-rollback" in (v if isinstance(v, str) else v.decode("utf-8", "replace"))
                                   for k, v in files.items() if k != backup.F_SECRETS)    # only in its own file
        out["identity_kept"] = util.read_text(paths.P(TT_DIR + "/identity.json")) is not None
        with open(os.path.join(IO, OUT + ".json"), "w", encoding="utf-8") as f:
            json.dump(out, f, ensure_ascii=False)


if __name__ == "__main__":
    unittest.main()
