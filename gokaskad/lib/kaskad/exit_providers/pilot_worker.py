"""Bounded protocol for the unprivileged Chromium subprocess. No log output."""
import json
import os
import resource
import sys
import time
import warnings


def _send(kind, **data):
    print(json.dumps(dict(kind=kind, **data), separators=(",", ":")), flush=True)


def _ask(kind, **data):
    _send(kind, **data)
    line = sys.stdin.buffer.readline(256)
    if not line:
        raise b._Stop("cancelled")
    return json.loads(line)


def choose(plans):
    return _ask("choose", plans=plans)


def approve(quote):
    return _ask("approve", quote=quote) is True


def observe(step, event=None):
    event = event or {}
    if "pipe" in event and step in ("catalog", "configure", "cart", "order"):
        pipe = event["pipe"]
        image = pipe.screen()
        if image:
            _send("screen", image=image, focus=getattr(pipe, "focus", [50, 50]), step=step)
    elif "boxes" not in event:
        _send("step", step=step, order_id=event.get("order_id"))


def main():
    os.umask(0o077)
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    warnings.filterwarnings("ignore", module=r"http\.cookiejar")
    try:
        if os.geteuid() == 0:
            raise b._Stop("blocked")
        provider, account, name = sys.argv[1:4]
        opt = {}
        if sys.argv[4:]:
            if provider not in ("adminvps", "cloudvps"):
                raise b._Stop("blocked")
            if sys.argv[4:] == ["provision"]:
                data = json.loads(sys.stdin.buffer.readline(4096))
                if not isinstance(data, dict) or set(data) not in ({"order_id", "quote"}, {"order_id", "quote", "host"}):
                    raise b._Stop("blocked")
                opt["provision"] = data
            elif sys.argv[4:] == ["resume"]:
                opt["resume"] = True
            else:
                raise b._Stop("blocked")
        receipt = driver.run(provider, account, name, choose, approve, observe, **opt)
        _send("receipt", receipt=receipt)
    except b._Stop as exc:
        _send("error", code=exc.args[0] if exc.args else "unavailable")
    except Exception:
        _send("error", code="unavailable")


if __name__ == "__main__":
    main()
