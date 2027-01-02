# 3.3.7.18 Г: a new inbound takes a random free /24 of the gateway network (kaskad.gw.addr.pick_pool); the tests written
# for the octets of before (10.77.1.x for WireGuard …) keep them — the tests of the random choice set it themselves
# (mock.patch.dict(os.environ) + addr.POOL_RNG). The environment goes to the kaskadctl the tests start, too.
import os

os.environ.setdefault("KASKAD_POOL_PICK", "standard")
