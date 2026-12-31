#!/usr/bin/env bash
# goVLESS — Telegram-API egress library: unified VLESS + AmneziaWG pool.
# Real working implementation: config vars, embedded python parser (gated by
# PARSER_VER), dedicated-xray bootstrap, AmneziaWG plumbing (kawg<i>+fwmark),
# egress_rebuild, import, manual/auto selection, loss sampler, htop-style TUI.
# App helpers used: log_*, gv_fetch, gv_step, t(), config helpers, bot.env
# (BOT_PROXY), GH_TOKEN, govless-bot restart hook.
# Entry modes (main): --egress-probe / --egress-awg-up / --egress-awg-down.

#  TELEGRAM API EGRESS — VLESS via dedicated xray ("Прокси для API Telegram")
# ═══════════════════════════════════════════════════════════════
EGRESS_DIR="${EGRESS_DIR:-/etc/govless/egress}"
EGRESS_XRAY="$EGRESS_DIR/xray"
EGRESS_UP="$EGRESS_DIR/upstream.txt"
EGRESS_CFG="$EGRESS_DIR/config.json"
EGRESS_PARSE_PY="$EGRESS_DIR/egress_parse.py"
EGRESS_PARSER_VER=11
EGRESS_SERVICE="govless-egress"
BOT_ENV="${BOT_ENV:-/etc/govless/bot.env}"
EGRESS_SOCKS_PORT="${EGRESS_SOCKS_PORT:-10808}"
EGRESS_API_PORT="${EGRESS_API_PORT:-10851}"
EGRESS_MAX="${EGRESS_MAX:-100}"
EGRESS_MSS="${EGRESS_MSS:-1000}"  # clamp egress MSS (tcpMaxSeg): fixes low-MTU paths where large Reality/Vision segments are dropped. 0 = no clamp.
EGRESS_LOSS="$EGRESS_DIR/loss.log"
EGRESS_PROBE_SVC="govless-egress-probe"
EGRESS_PROBE_BIN="${EGRESS_PROBE_BIN:-/usr/local/bin/govless-egress-probe}"
AWG_DIR="$EGRESS_DIR/awg"
AWG_GO="$AWG_DIR/amneziawg-go"
AWG_TOOL="$AWG_DIR/awg"
AWG_REPO="${AWG_REPO:-potap1978/go-all}"
# Path to the AmneziaWG binaries inside AWG_REPO. Set AWG_BIN_DIR=bin when
# AWG_REPO points at a single-product repository instead of the monorepo.
AWG_BIN_DIR="${AWG_BIN_DIR:-govless/bin}"
# Observatory health-probe MUST be plain HTTP: xray's internal HTTPS probe can
# fail with "tls: CurvePreferences includes unsupported curve" on go1.26+ builds,
# which would mark every (working) upstream dead. Using a literal IPv4 HTTP URL
# also eliminates any circular dependency between Observatory and internal DNS.
EGRESS_OBSPROBE="${EGRESS_OBSPROBE:-http://1.1.1.1/cdn-cgi/trace}"
EGRESS_TESTURL="${EGRESS_TESTURL:-https://api.telegram.org/}"
# Dedicated egress xray (independent of any panel binary). If GitHub "latest"
# (stable, no pre-releases) can't be queried, fall back to a known-good STABLE
# build — some pre-releases break OUTBOUND TLS (the curve bug noted above).
EGRESS_XVER_FALLBACK="${EGRESS_XVER_FALLBACK:-v26.3.27}"
BOLD='\033[1m'; DIM='\033[2m'

# Count non-blank keys as ONE clean integer (grep -c prints "0" AND exits 1 on
# an empty file, so a bare `|| echo 0` yields "0\n0" and breaks integer tests).
_egr_count() { local n; n=$(grep -c . "$EGRESS_UP" 2>/dev/null || true); echo "${n:-0}"; }

# ── Write the embedded VLESS->xray parser to disk (single-file app) ──────────
egress_ensure_parser() {
    mkdir -p "$EGRESS_DIR"; chmod 700 "$EGRESS_DIR" 2>/dev/null || true
    if [ -f "$EGRESS_PARSE_PY" ] && grep -q 'PARSER_VER=11' "$EGRESS_PARSE_PY" 2>/dev/null; then return 0; fi
    cat > "$EGRESS_PARSE_PY" <<'PYEOF'
#!/usr/bin/env python3
# PARSER_VER=11 — goVLESS unified egress parser: VLESS + AmneziaWG in one pool.
# Inputs: vless:// , vless subscription (base64), AWG vpn:// (Amnezia), AWG .conf (v1.5/v2.0).
# Pool storage: one line per key — "vless://..." OR "awg://<base64(json record)>".
import sys, json, base64, argparse, urllib.parse, re, ipaddress

MAX_KEYS = 100
AWG_IFACE_KEYS = ["Jc","Jmin","Jmax","S1","S2","S3","S4","H1","H2","H3","H4","I1","I2","I3","I4","I5"]
_AWG_KEY_MAP = {k.lower(): k for k in AWG_IFACE_KEYS}
AWG_MARK_BASE = 256   # xray sockopt mark / route table = AWG_MARK_BASE + index
_B64_CONT_RE = re.compile(r"^[A-Za-z0-9_\-+/]+={0,2}$|^={1,2}$")

# ───────────────────────── helpers ─────────────────────────
def _b64e(s): return base64.urlsafe_b64encode(s.encode()).decode().rstrip("=")
def _b64d(s): return base64.urlsafe_b64decode(s + "="*(-len(s) % 4)).decode("utf-8","replace")

def _clean_field(s, default="?"):
    c = re.sub(r"[\x00-\x1f\x7f]+", " ", "" if s is None else str(s)).strip()
    c = re.sub(r" {2,}", " ", c)
    return c if c else default

def _parse_qs_plus(query):
    return urllib.parse.parse_qs((query or "").replace("+", "%2B"))

def _maybe_b64_vless(text):
    t = "".join(text.split())
    if not t or "vless://" in text or "vpn://" in text: return text
    s = t.rstrip("=")
    if not s or len(s) % 4 == 1: return text
    padded = s + "=" * (-len(s) % 4)
    url_first = ("-" in s or "_" in s) and not ("+" in s or "/" in s)
    decs = (
        (lambda b: base64.b64decode(b, altchars=b"-_", validate=True),
         lambda b: base64.b64decode(b, validate=True))
        if url_first else
        (lambda b: base64.b64decode(b, validate=True),
         lambda b: base64.b64decode(b, altchars=b"-_", validate=True))
    )
    for dec in decs:
        try:
            out = dec(padded).decode("utf-8","ignore")
            if "vless://" in out or "vpn://" in out or "[interface]" in out.lower(): return out
        except Exception: pass
    return text

def _q1(qs, key, default=""):
    v = qs.get(key); return v[0] if v else default

def _is_ip(host):
    try:
        ipaddress.ip_address((host or "").strip().strip("[]"))
        return True
    except ValueError:
        return False

def _clamp_mtu(val, default=1280):
    try:
        m = int(str(val).strip())
    except Exception:
        return default
    if m < 1200: return 1200
    if m > 1420: return 1420
    return m

# ───────────────────────── VLESS ─────────────────────────
def vless_outbound(link, tag, mss=0):
    try:
        u = urllib.parse.urlparse(link)
        if u.scheme != "vless": return None
        uuid = urllib.parse.unquote(u.username or "").strip(); host = (u.hostname or "").strip()
        port = 443 if u.port is None else u.port
        if not uuid or not host or port<1 or port>65535: return None
        qs = _parse_qs_plus(u.query)
        net = (_q1(qs,"type","tcp") or "tcp").strip()
        if net=="raw": net="tcp"
        elif net=="splithttp": net="xhttp"
        sec = (_q1(qs,"security","none") or "none").strip()
        if net not in ("tcp","grpc","ws","xhttp"): return None
        if sec not in ("none","reality","tls"): return None
        if sec=="reality" and net not in ("tcp","grpc","xhttp"): return None
        if sec=="reality" and not _q1(qs,"pbk").strip(): return None
        sni=_q1(qs,"sni") or _q1(qs,"host") or host; fp=(_q1(qs,"fp","safari") or "safari").strip() or "safari"
        if fp.lower() in ("randomized","random"):
            sys.stderr.write("warn: vless fp=%s may fail on Go 1.26 Xray clients (tls: CurvePreferences includes unsupported curve); recommended: safari\n"%fp)
        flow=_q1(qs,"flow",""); alpn=_q1(qs,"alpn","")
        user={"id":uuid,"encryption":"none"}
        if flow and net=="tcp": user["flow"]=flow
        stream={"network":net,"security":sec}
        if sec=="reality":
            stream["realitySettings"]={"serverName":sni,"fingerprint":fp,"publicKey":_q1(qs,"pbk").strip(),"shortId":_q1(qs,"sid").strip(),"spiderX":_q1(qs,"spx","/") or "/"}
        elif sec=="tls":
            tls={"serverName":sni,"fingerprint":fp}
            if _q1(qs,"allowInsecure","0") in ("1","true"): tls["allowInsecure"]=True
            if alpn: tls["alpn"]=[a for a in alpn.replace("%2C",",").split(",") if a]
            stream["tlsSettings"]=tls
        if net=="tcp": stream["tcpSettings"]={"header":{"type":"none"}}
        elif net=="grpc":
            grpc={"serviceName":_q1(qs,"serviceName"),"multiMode":_q1(qs,"mode")=="multi"}
            auth=_q1(qs,"authority").strip()
            if auth: grpc["authority"]=auth
            stream["grpcSettings"]=grpc
        elif net=="ws": stream["wsSettings"]={"path":_q1(qs,"path","/") or "/","headers":{"Host":_q1(qs,"host") or sni}}
        elif net=="xhttp":
            stream["xhttpSettings"]={"path":_q1(qs,"path","/") or "/","host":_q1(qs,"host") or sni,"mode":_q1(qs,"mode","auto") or "auto"}
        stream["sockopt"]={"domainStrategy":"UseIPv4v6","tcpKeepAliveIdle":100,"tcpKeepAliveInterval":15,"tcpNoDelay":True}
        if mss and mss>0: stream["sockopt"]["tcpMaxSeg"]=mss
        return {"tag":tag,"protocol":"vless","settings":{"vnext":[{"address":host,"port":port,"users":[user]}]},"streamSettings":stream}
    except Exception as e:
        sys.stderr.write("skip vless (%s)\n"%e); return None

def vless_label(link):
    try:
        u=urllib.parse.urlparse(link); host=_clean_field(u.hostname,"?"); port=443 if u.port is None else u.port
        host_disp="[%s]"%host if (":" in host and not host.startswith("[")) else host
        hp=_clean_field("%s:%s"%(host_disp,port),"?")
        qs=_parse_qs_plus(u.query); raw_name=urllib.parse.unquote(u.fragment) if u.fragment else ""
        name=_clean_field(raw_name,hp)
        sec=_clean_field(_q1(qs,"security","none") or "none","none")
        net=_clean_field(_q1(qs,"type","tcp") or "tcp","tcp")
        return {"name":name,"host":hp,"sec":sec,"net":net}
    except Exception: return {"name":"?","host":"?","sec":"?","net":"?"}

# ───────────────────────── AmneziaWG ─────────────────────────
def awg_from_vpn(blob):
    s = (blob[len("vpn://"):] if blob.startswith("vpn://") else blob).strip().rstrip("=")
    raw = base64.urlsafe_b64decode(s + "="*(-len(s)%4))
    data=None
    for skip in (4,0):
        try: data=__import__("zlib").decompress(raw[skip:]); break
        except Exception: pass
    if data is None: raise ValueError("vpn decompress")
    j=json.loads(data.decode("utf-8","replace")); name=_clean_field(j.get("description"),"amnezia")
    awg=None
    for c in j.get("containers",[]):
        if isinstance(c,dict) and "awg" in c: awg=c["awg"]; break
    if not awg: raise ValueError("no awg container")
    lc=awg.get("last_config"); conf=""; params={}; lj={}
    if lc:
        lj=json.loads(lc); conf=lj.get("config","")
        for k in AWG_IFACE_KEYS:
            if lj.get(k) is not None and str(lj.get(k)) != "": params[k]=str(lj[k])
        conf=conf.replace("$PRIMARY_DNS",str(j.get("dns1") or "1.1.1.1")).replace("$SECONDARY_DNS",str(j.get("dns2") or "1.0.0.1"))
    rec=awg_from_conf(conf,name)
    if not rec.get("mtu") and (lj.get("mtu") or lj.get("MTU")):
        rec["mtu"]=str(lj.get("mtu") or lj.get("MTU"))
    for k,v in params.items(): rec["params"][k]=v
    return rec

def awg_from_conf(text,name=None):
    # Strip '#' comments line-by-line BEFORE collapsing/splitting headers & keys
    # so commented-out '# Endpoint = ...' is never uncommented and inline comments never leak.
    t=re.sub(r"(?m)#.*$", "", text)
    # Tolerate a paste whose newlines collapsed to spaces and/or lost the section
    # brackets (common over SSH/terminal): re-insert breaks before headers & keys.
    t=re.sub(r"\[?\s*(Interface|Peer)\s*\]", lambda m: "\n["+m.group(1).capitalize()+"]\n", t, flags=re.I)
    _wgk="Address|DNS|PrivateKey|PublicKey|PresharedKey|AllowedIPs|Endpoint|PersistentKeepalive|ListenPort|MTU|Jc|Jmin|Jmax|S1|S2|S3|S4|H1|H2|H3|H4|I1|I2|I3|I4|I5"
    t=re.sub(r"[ \t]+(?=(?:"+_wgk+r")[ \t]*=)", "\n", t)
    rec={"t":"awg","name":_clean_field(name,"amneziawg"),"address":"","private_key":"","mtu":"","params":{},
         "peer":{"public_key":"","preshared_key":"","allowed_ips":"0.0.0.0/0","endpoint":"","keepalive":"25"}}
    sec=None
    for line in t.splitlines():
        line=line.strip()
        if not line or line.startswith("#"): continue
        ll=line.lower()
        if ll.startswith("[interface]"): sec="i"; continue
        if ll.startswith("[peer]"): sec="p"; continue
        if "=" not in line: continue
        k,_,v=line.partition("="); k=k.strip(); v=v.strip(); kl=k.lower()
        if sec=="i":
            if kl=="address":
                _addrs=[a.strip() for a in v.split(",") if a.strip()]
                rec["address"]=next((a for a in _addrs if "." in a), _addrs[0] if _addrs else "")
            elif kl=="privatekey": rec["private_key"]=v
            elif kl=="mtu": rec["mtu"]=v
            elif kl in _AWG_KEY_MAP and v != "": rec["params"][_AWG_KEY_MAP[kl]]=v
        elif sec=="p":
            if kl=="publickey": rec["peer"]["public_key"]=v
            elif kl=="presharedkey": rec["peer"]["preshared_key"]=v
            elif kl=="allowedips": rec["peer"]["allowed_ips"]=v
            elif kl=="endpoint": rec["peer"]["endpoint"]=v
            elif kl=="persistentkeepalive": rec["peer"]["keepalive"]=v
    if not rec["private_key"] or not rec["peer"]["public_key"] or not rec["peer"]["endpoint"]:
        raise ValueError("awg conf missing key/pubkey/endpoint")
    return rec

def awg_version(rec):
    p=rec["params"]
    return "2.0" if (p.get("S3") or p.get("S4") or any(p.get("I%d"%i) for i in range(1,6))) else "1.5"

def awg_setconf(rec):
    p=rec["params"]; out=["[Interface]","PrivateKey = %s"%rec["private_key"]]
    for k in AWG_IFACE_KEYS:
        if p.get(k) is not None and str(p.get(k)) != "": out.append("%s = %s"%(k,p[k]))
    pe=rec["peer"]
    _aips=[a.strip() for a in pe["allowed_ips"].split(",") if a.strip()]
    allowed=", ".join(a for a in _aips if "." in a) or "0.0.0.0/0"
    out+=["","[Peer]","PublicKey = %s"%pe["public_key"]]
    if pe["preshared_key"]: out.append("PresharedKey = %s"%pe["preshared_key"])
    out+=["AllowedIPs = %s"%allowed,"Endpoint = %s"%pe["endpoint"],"PersistentKeepalive = %s"%(pe["keepalive"] or "25")]
    return "\n".join(out)

def awg_outbound(rec, tag, idx):
    return {"tag":tag,"protocol":"freedom","settings":{},
            "streamSettings":{"sockopt":{"domainStrategy":"ForceIPv4","mark":AWG_MARK_BASE+idx,"tcpMaxSeg":1160,"tcpNoDelay":True}}}

def _extract_vpn_records(raw):
    recs=[]; lines=raw.replace("\r","\n").split("\n"); i=0
    while i<len(lines):
        line=lines[i]; tokens=list(re.finditer(r"vpn://[A-Za-z0-9_\-+/=]+", line))
        if not tokens: i+=1; continue
        for m in tokens[:-1]:
            try: recs.append(awg_from_vpn(m.group(0)))
            except Exception as e: sys.stderr.write("skip vpn (%s)\n"%e)
        last_tok=tokens[-1].group(0); tail_after=line[tokens[-1].end():].strip()
        parts=[last_tok]; j=i
        if not tail_after and not last_tok.endswith("=="):
            while j+1<len(lines):
                nxt=lines[j+1].strip()
                if "=" in parts[-1]:
                    if parts[-1].endswith("=") and not parts[-1].endswith("==") and nxt=="=":
                        parts.append(nxt); j+=1
                    break
                if nxt and _B64_CONT_RE.match(nxt):
                    parts.append(nxt); j+=1
                    if nxt.endswith("=="): break
                else: break
        parsed=None; last_err=None
        for end_k in range(len(parts),0,-1):
            try: parsed=awg_from_vpn("".join(parts[:end_k])); i=i+(end_k-1); break
            except Exception as e:
                if last_err is None: last_err=e
        if parsed is not None: recs.append(parsed)
        else: sys.stderr.write("skip vpn (%s)\n"%last_err)
        i+=1
    return recs

# ───────────────────────── extract (any input -> pool lines) ─────────────────────────
def extract(raw):
    raw=_maybe_b64_vless(raw); seen=[]; out=[]
    def add(x):
        if x and x not in seen: seen.append(x); out.append(x)
    # AWG .conf (newline- or space-collapsed; tolerate mangled brackets; ignore '#' comments)
    raw_nc=re.sub(r"(?m)#.*$", "", raw)
    if re.search(r'PrivateKey\s*=', raw_nc, re.I) and re.search(r'Endpoint\s*=', raw_nc, re.I):
        parts=re.split(r'(?=\[?\s*Interface\s*\])', raw_nc, flags=re.I)
        parts=[x for x in parts if re.search(r'PrivateKey\s*=', x, re.I) and re.search(r'Endpoint\s*=', x, re.I)] or [raw_nc]
        for b in parts:
            try: add("awg://"+_b64e(json.dumps(awg_from_conf(b))))
            except Exception as e: sys.stderr.write("skip conf (%s)\n"%e)
    # AWG vpn:// tokens (including multi-line terminal-wrapped pastes)
    for rec in _extract_vpn_records(raw):
        add("awg://"+_b64e(json.dumps(rec)))
    # VLESS lines (validate outbound so broken/unsupported keys never desync upstream.txt from build_config)
    for line in raw.replace("\r","\n").split("\n"):
        line=line.strip()
        if line.startswith("vless://") and vless_outbound(line,"out_1") is not None:
            add(line)
    return out[:MAX_KEYS]

def pool_label(line):
    if line.startswith("awg://"):
        try:
            r=json.loads(_b64d(line[6:]))
            host=_clean_field(r["peer"]["endpoint"],"?")
            name=_clean_field(r.get("name"),"awg")
            sec=_clean_field("amnezia-"+awg_version(r),"amnezia")
            return {"name":name,"host":host,"sec":sec,"net":"udp"}
        except Exception:
            return {"name":"awg(bad)","host":"?","sec":"amnezia","net":"udp"}
    d=vless_label(line); hp=_clean_field(d.get("host"),"?")
    return {"name":_clean_field(d.get("name"),hp),"host":hp,"sec":_clean_field(d.get("sec"),"none"),"net":_clean_field(d.get("net"),"tcp")}

# ───────────────────────── config (mixed xray) ─────────────────────────
def build_config(lines, socks_port, probe_url, strategy, probe_interval, max_keys, api_port, mss, skip_awg=False):
    outbounds=[]; tags=[]; awg_tags=[]; vless_domains=[]
    for i,line in enumerate(lines[:max_keys], start=1):
        tag="out_%d"%i
        if line.startswith("awg://"):
            if skip_awg: continue
            try: ob=awg_outbound(json.loads(_b64d(line[6:])),tag,i)
            except Exception as e: sys.stderr.write("skip awg (%s)\n"%e); ob=None
            if ob: outbounds.append(ob); tags.append(tag); awg_tags.append(tag)
        else:
            ob=vless_outbound(line,tag,mss)
            if ob:
                outbounds.append(ob); tags.append(tag)
                addr=ob["settings"]["vnext"][0]["address"]
                if addr and not _is_ip(addr):
                    dl=addr.lower()
                    if dl not in vless_domains: vless_domains.append(dl)
    if not outbounds: sys.stderr.write("no valid keys\n"); sys.exit(2)
    outbounds.append({"tag":"direct","protocol":"freedom","settings":{},"streamSettings":{"sockopt":{"domainStrategy":"UseIPv4"}}})
    outbounds.append({"tag":"block","protocol":"blackhole"})
    api_services=["RoutingService","ObservatoryService","StatsService"] if len(tags)>1 else ["StatsService"]
    cfg={"log":{"loglevel":"warning"},"stats":{},"api":{"tag":"api","services":api_services},
         "inbounds":[{"tag":"socks-in","listen":"127.0.0.1","port":socks_port,"protocol":"socks","settings":{"udp":True,"auth":"noauth"},"sniffing":{"enabled":False}},
                     {"tag":"api-in","listen":"127.0.0.1","port":api_port,"protocol":"dokodemo-door","settings":{"address":"127.0.0.1"}}],
         "outbounds":outbounds,
         "policy":{"levels":{"0":{"connIdle":300,"handshake":4,"uplinkOnly":2,"downlinkOnly":5}},"system":{"statsInboundUplink":True,"statsInboundDownlink":True}}}
    routing={"domainStrategy":"AsIs","rules":[{"type":"field","inboundTag":["api-in"],"outboundTag":"api"}]}
    use_dns_awg=False
    if awg_tags:
        dns_servers=[]
        if vless_domains:
            dns_servers.append({"address":"localhost","domains":["full:%s"%d for d in vless_domains],"queryStrategy":"UseIP","skipFallback":True,"finalQuery":True})
        if len(tags)>1:
            dns_servers.append({"address":"tcp://1.1.1.1:53","timeoutMs":1500})
            use_dns_awg=(tags[0] not in awg_tags or len(awg_tags)>1)
            if use_dns_awg:
                awg_dns_addrs=("tcp://8.8.8.8:53","tcp://9.9.9.9:53","tcp://1.0.0.1:53")
                for addr in awg_dns_addrs[:min(len(awg_tags),len(awg_dns_addrs))]:
                    dns_servers.append({"address":addr,"tag":"dns-awg","timeoutMs":2000})
            else:
                dns_servers.append({"address":"tcp://8.8.8.8:53","timeoutMs":2000})
            cfg["dns"]={"tag":"dns-in","queryStrategy":"UseIPv4","enableParallelQuery":True,"servers":dns_servers}
        else:
            dns_servers.append("tcp://1.1.1.1:53")
            dns_servers.append("tcp://8.8.8.8:53")
            cfg["dns"]={"tag":"dns-in","queryStrategy":"UseIPv4","servers":dns_servers}
    if len(tags)<=1:
        if awg_tags:
            routing["rules"].append({"type":"field","inboundTag":["dns-in"],"outboundTag":tags[0]})
        routing["rules"].append({"type":"field","inboundTag":["socks-in"],"outboundTag":tags[0]})
    else:
        cfg["observatory"]={"subjectSelector":["out_"],"probeURL":probe_url,"probeInterval":probe_interval,"enableConcurrency":True}
        balancers=[{"tag":"bot-bal","selector":["out_"],"strategy":{"type":strategy},"fallbackTag":tags[0]}]
        if awg_tags:
            routing["rules"].append({"type":"field","inboundTag":["dns-in"],"balancerTag":"bot-bal"})
            if use_dns_awg:
                if len(awg_tags)>1:
                    balancers.append({"tag":"dns-bal","selector":list(awg_tags),"strategy":{"type":"roundRobin"},"fallbackTag":awg_tags[0]})
                    routing["rules"].append({"type":"field","inboundTag":["dns-awg"],"balancerTag":"dns-bal"})
                else:
                    routing["rules"].append({"type":"field","inboundTag":["dns-awg"],"outboundTag":awg_tags[0]})
        routing["balancers"]=balancers
        routing["rules"].append({"type":"field","inboundTag":["socks-in"],"balancerTag":"bot-bal"})
    cfg["routing"]=routing
    return cfg, len(tags)

# ───────────────────────── main ─────────────────────────
def main():
    ap=argparse.ArgumentParser(); sub=ap.add_subparsers(dest="cmd",required=True)
    sub.add_parser("extract"); sub.add_parser("list")
    al=sub.add_parser("awglist")
    ac=sub.add_parser("awgconf"); ac.add_argument("idx",type=int)
    c=sub.add_parser("config")
    c.add_argument("--socks-port",type=int,default=10808); c.add_argument("--api-port",type=int,default=10851)
    c.add_argument("--probe",default="http://1.1.1.1/cdn-cgi/trace"); c.add_argument("--strategy",default="leastPing")
    c.add_argument("--probe-interval",default="10s"); c.add_argument("--max",type=int,default=MAX_KEYS); c.add_argument("--mss",type=int,default=0)
    c.add_argument("--skip-awg",action="store_true")
    a=ap.parse_args(); raw=sys.stdin.read()
    if a.cmd=="extract":
        for l in extract(raw): print(l)
    elif a.cmd=="list":
        for l in [x for x in raw.splitlines() if x.strip()]:
            d=pool_label(l.strip()); print("%s\t%s\t%s\t%s"%(d["name"],d["host"],d["sec"],d["net"]))
    elif a.cmd=="awglist":
        i=0
        for l in [x for x in raw.splitlines() if x.strip()]:
            i+=1; l=l.strip()
            if l.startswith("awg://"):
                try: r=json.loads(_b64d(l[6:]))
                except Exception: continue
                addr=_clean_field(r.get("address") or "10.8.0.2/32","10.8.0.2/32")
                host=_clean_field(r["peer"]["endpoint"].rsplit(":",1)[0].strip("[]"),"?")
                mtu=_clamp_mtu(r.get("mtu"),1280)
                print("%d\tkawg%d\t%d\t%d\t%s\t%s\t%d"%(i,i,AWG_MARK_BASE+i,AWG_MARK_BASE+i,addr,host,mtu))
    elif a.cmd=="awgconf":
        i=0
        for l in [x for x in raw.splitlines() if x.strip()]:
            i+=1
            if i==a.idx and l.strip().startswith("awg://"):
                try: print(awg_setconf(json.loads(_b64d(l.strip()[6:])))); return
                except Exception as e: sys.stderr.write("awgconf bad (%s)\n"%e); sys.exit(3)
        sys.exit(3)
    else:
        lines=[x.strip() for x in raw.splitlines() if x.strip()]  # config consumes normalized pool lines verbatim
        cfg,n=build_config(lines,a.socks_port,a.probe,a.strategy,a.probe_interval,a.max,a.api_port,a.mss,skip_awg=a.skip_awg)
        sys.stderr.write("parsed %d key(s)\n"%n); print(json.dumps(cfg,indent=2))

if __name__=="__main__": main()
PYEOF
    chmod 600 "$EGRESS_PARSE_PY" 2>/dev/null || true
}

# ── Locate an xray binary (prefer our dedicated one) ────────────────────────
egress_xray_bin() {
    [ -x "$EGRESS_XRAY" ] && { echo "$EGRESS_XRAY"; return 0; }
    local c
    for c in /usr/local/bin/xray /usr/bin/xray $(ls /usr/local/x-ui/bin/xray-* 2>/dev/null || true); do
        [ -x "$c" ] && { echo "$c"; return 0; }
    done
    return 1
}

# ── Ensure a known-good dedicated egress xray (independent of any panel) ─────
egress_ensure_xray() {
    [ -x "$EGRESS_XRAY" ] && return 0
    mkdir -p "$EGRESS_DIR"; chmod 700 "$EGRESS_DIR" 2>/dev/null
    local arch z
    arch="${EGRESS_ARCH:-$(uname -m)}"
    case "$arch" in
        x86_64|amd64)  z="Xray-linux-64.zip" ;;
        aarch64|arm64) z="Xray-linux-arm64-v8a.zip" ;;
        armv7l)        z="Xray-linux-arm32-v7a.zip" ;;
        *)
            echo -e "${RED}$(t egr_xray_dl_fail) (unsupported arch: ${arch})${NC}" >&2
            return 1
            ;;
    esac
    # GitHub API may return pretty-printed or single-line JSON; parse via python3
    # with sed fallback and accept only strict vX.Y.Z tags.
    local ver js re='^v[0-9]+\.[0-9]+\.[0-9]+$'
    js=$(curl -q -fsSL --connect-timeout 15 --max-time 30 \
        https://api.github.com/repos/XTLS/Xray-core/releases/latest 2>/dev/null) || js=""
    ver=$(printf '%s' "$js" | python3 -c 'import json,sys; print(json.load(sys.stdin)["tag_name"])' 2>/dev/null) || ver=""
    [ -n "$ver" ] || ver=$(printf '%s' "$js" | sed -n 's/.*"tag_name"[[:space:]]*:[[:space:]]*"\([^"]*\)".*/\1/p' | head -n1) || ver=""
    [[ "$ver" =~ $re ]] || ver="$EGRESS_XVER_FALLBACK"
    echo -e "${YELLOW}[*] $(tf egr_xray_dl "$ver")${NC}"
    local zf="$EGRESS_DIR/.xray.zip" df="$EGRESS_DIR/.xray.zip.dgst"
    local base_url="https://github.com/XTLS/Xray-core/releases/download/${ver}/${z}"
    curl -q -fsSL --retry 3 --connect-timeout 15 --max-time 120 \
        --speed-limit 1024 --speed-time 15 \
        -o "$zf" "$base_url" \
        || { echo -e "${RED}$(t egr_xray_dl_fail)${NC}"; rm -f "$zf"; return 1; }
    # Verify SHA-256 against the upstream .dgst file when available.
    local want_sha="" got_sha=""
    if curl -q -fsSL --retry 2 --connect-timeout 15 --max-time 30 \
            --speed-limit 1024 --speed-time 15 \
            -o "$df" "${base_url}.dgst" 2>/dev/null && [ -s "$df" ]; then
        want_sha=$(awk '
            /^[[:space:]]*SHA(2-)?256[[:space:]]*=/ {
                sub(/^[^=]*=[[:space:]]*/, "")
                sub(/[[:space:]].*$/, "")
                print tolower($0)
                exit
            }
        ' "$df" 2>/dev/null || true)
        if [[ "$want_sha" =~ ^[0-9a-f]{64}$ ]]; then
            if command -v sha256sum >/dev/null 2>&1; then
                got_sha=$(sha256sum "$zf" 2>/dev/null | awk '{print tolower($1)}' || true)
            elif command -v shasum >/dev/null 2>&1; then
                got_sha=$(shasum -a 256 "$zf" 2>/dev/null | awk '{print tolower($1)}' || true)
            else
                got_sha=$(python3 -c 'import hashlib,sys; print(hashlib.sha256(open(sys.argv[1],"rb").read()).hexdigest().lower())' "$zf" 2>/dev/null || true)
            fi
            if [ -n "$got_sha" ] && [ "$got_sha" != "$want_sha" ]; then
                echo -e "${RED}$(t egr_xray_dl_fail) (SHA-256 mismatch)${NC}" >&2
                rm -f "$zf" "$df"
                return 1
            fi
        fi
    fi
    rm -f "$df" 2>/dev/null || true
    # Extract to a temp dir, then mv — overwriting a *running* binary in place
    # fails with "Text file busy".
    rm -rf "$EGRESS_DIR/.x"; mkdir -p "$EGRESS_DIR/.x"
    if command -v unzip >/dev/null 2>&1; then
        unzip -oq "$zf" xray -d "$EGRESS_DIR/.x" 2>/dev/null || true
    else
        python3 -c 'import sys,zipfile; zipfile.ZipFile(sys.argv[1]).extract("xray", sys.argv[2])' "$zf" "$EGRESS_DIR/.x" 2>/dev/null || true
    fi
    mv -f "$EGRESS_DIR/.x/xray" "$EGRESS_XRAY" 2>/dev/null || true
    chmod +x "$EGRESS_XRAY" 2>/dev/null || true
    rm -rf "$EGRESS_DIR/.x" "$zf" "$df"
    [ -x "$EGRESS_XRAY" ]
}

# ── Which upstream the balancer is currently using (1-based index) ──────────
egress_active_index() {
    local xray; xray=$(egress_xray_bin) || return 1
    systemctl is-active --quiet "$EGRESS_SERVICE" 2>/dev/null || return 1
    if [ "$(_egr_count)" -le 1 ] || ! grep -q '"bot-bal"' "$EGRESS_CFG" 2>/dev/null; then
        local sole=""
        sole=$(sed -n 's/.*"outboundTag":[[:space:]]*"out_\([0-9][0-9]*\)".*/\1/p' "$EGRESS_CFG" 2>/dev/null | tail -n1 || true)
        echo "${sole:-1}"
        return 0
    fi
    "$xray" api bi --server="127.0.0.1:${EGRESS_API_PORT}" -timeout 3 bot-bal 2>/dev/null \
        | awk '/Selecting Override:/{getline; if(match($0,/out_[0-9]+/)){s=substr($0,RSTART,RLENGTH); gsub(/[^0-9]/,"",s); if(s!=""){print s; exit}} next}
               /Selects:/{getline; if(match($0,/out_[0-9]+/)){s=substr($0,RSTART,RLENGTH); gsub(/[^0-9]/,"",s); print s; exit}}'
}

# ── BOT_PROXY lives in /etc/govless/bot.env (govless-bot reads it via aiohttp-socks) ──
egress_set_bot_proxy() {
    local val="$1" tmp
    mkdir -p "$(dirname "$BOT_ENV")" 2>/dev/null || true
    if [ ! -f "$BOT_ENV" ]; then
        ( umask 077; : > "$BOT_ENV" ) 2>/dev/null || touch "$BOT_ENV" 2>/dev/null || true
    fi
    tmp="${BOT_ENV}.egr.$$"
    (
        umask 077
        # Single awk pass guarantees every existing line gets a trailing newline
        # before replacing/appending BOT_PROXY=, preventing line concatenation.
        EGR_PROXY_VAL="$val" awk '
            BEGIN { v = ENVIRON["EGR_PROXY_VAL"]; found = 0 }
            /^BOT_PROXY=/ {
                if (!found) { print "BOT_PROXY=" v; found = 1 }
                next
            }
            { print }
            END { if (!found) print "BOT_PROXY=" v }
        ' "$BOT_ENV" > "$tmp"
    )
    if getent group govless >/dev/null 2>&1; then
        chown root:govless "$tmp" 2>/dev/null || true
        chmod 0640 "$tmp" 2>/dev/null || true
    else
        chmod 0600 "$tmp" 2>/dev/null || true
    fi
    mv -f "$tmp" "$BOT_ENV"
}

# ── Wait briefly for local SOCKS5 listener before restarting govless-bot ─────
_egress_wait_socks_ready() {
    local port="${EGRESS_SOCKS_PORT:-10808}" tries="${EGRESS_READY_TRIES:-25}" i=0
    while [ "$i" -lt "$tries" ]; do
        if (exec 3<>"/dev/tcp/127.0.0.1/${port}") 2>/dev/null; then
            return 0
        fi
        i=$((i + 1))
        sleep 0.2
    done
    return 1
}

# ── Write /etc/govless/egress/apply-override.sh helper (0755) ───────────────
egress_write_apply_override() {
    local xray="$1" script="${EGRESS_DIR}/apply-override.sh"
    mkdir -p "$EGRESS_DIR"; chmod 700 "$EGRESS_DIR" 2>/dev/null || true
    cat > "$script" <<EOF
#!/usr/bin/env bash
ov="${EGRESS_DIR}/.override"
up="${EGRESS_UP}"
xray="${xray}"
api_port="${EGRESS_API_PORT}"
[ -s "\$ov" ] && [ -s "\$up" ] && [ -x "\$xray" ] || exit 0
idx=\$(tr -d '[:space:]' < "\$ov" 2>/dev/null || true)
n=\$(grep -c . "\$up" 2>/dev/null || true)
n="\${n:-0}"
case "\$idx" in
    ''|*[!0-9]*) rm -f "\$ov" 2>/dev/null || true; exit 0 ;;
esac
idx=\$((10#\$idx))
if [ "\$n" -le 1 ] || [ "\$idx" -lt 1 ] || [ "\$idx" -gt "\$n" ]; then
    rm -f "\$ov" 2>/dev/null || true
    exit 0
fi
i=0
while [ "\$i" -lt 25 ]; do
    if "\$xray" api bo --server="127.0.0.1:\${api_port}" -b bot-bal "out_\${idx}" >/dev/null 2>&1; then
        exit 0
    fi
    i=\$((i + 1))
    sleep 0.2
done
exit 0
EOF
    chmod 0755 "$script" 2>/dev/null || true
}

# ── Write + enable the egress systemd service ───────────────────────────────
egress_write_service() {
    local skip_awg="${1:-0}" xray sysd_dir="${EGRESS_SYSTEMD_DIR:-/etc/systemd/system}"
    xray=$(egress_xray_bin) || { echo -e "${RED}$(t egr_no_xray)${NC}"; return 1; }
    egress_write_apply_override "$xray"
    mkdir -p "$sysd_dir" 2>/dev/null || true
    local awg_after="" iface_i=""
    if [ "$skip_awg" != "1" ] && [ -s "$EGRESS_UP" ] && egress_pool_has_awg && [ -f "$EGRESS_PARSE_PY" ]; then
        while IFS=$'\t' read -r _ iface_i _; do
            [ -n "$iface_i" ] && awg_after="${awg_after} govless-awg@${iface_i}.service"
        done < <(python3 "$EGRESS_PARSE_PY" awglist < "$EGRESS_UP" 2>/dev/null || true)
    fi
    cat > "${sysd_dir}/${EGRESS_SERVICE}.service" <<UNIT
[Unit]
Description=goVLESS Telegram API egress (xray client, failover SOCKS5)
After=network-online.target${awg_after}
Wants=network-online.target
StartLimitIntervalSec=0
[Service]
Type=simple
ExecStart=${xray} run -c ${EGRESS_CFG}
ExecStartPost=-/bin/bash ${EGRESS_DIR}/apply-override.sh
Restart=always
RestartSec=5
LimitNOFILE=1048576
[Install]
WantedBy=multi-user.target
UNIT
    systemctl daemon-reload
    systemctl enable "${EGRESS_SERVICE}" >/dev/null 2>&1 || true
    systemctl restart "${EGRESS_SERVICE}"
    egress_probe_install
}

# ── AmneziaWG support: per-key amneziawg-go interface + fwmark route ─────────
awg_go_bin()  { [ -x "$AWG_GO" ] && { echo "$AWG_GO"; return 0; }; [ -x /usr/local/bin/amneziawg-go ] && { echo /usr/local/bin/amneziawg-go; return 0; }; return 1; }
awg_tool_bin(){ [ -x "$AWG_TOOL" ] && { echo "$AWG_TOOL"; return 0; }; [ -x /usr/local/bin/awg ] && { echo /usr/local/bin/awg; return 0; }; return 1; }
egress_pool_has_awg() { grep -q '^awg://' "$EGRESS_UP" 2>/dev/null; }

# Бинарники ядра AmneziaWG лежат в bin/ того же клона goVLESS, из которого
# запущен скрипт. Ищем их рядом со скриптом, затем в штатных местах установки.
egress_awg_copy_from_checkout() {
    local arch="$1" root copied=0
    # AWG_CHECKOUT_ROOTS переопределяет список мест — нужно только тестам, чтобы
    # на живом сервере сымитировать «ядра нет нигде» (иначе его найдёт /opt).
    local -a roots
    if [ -n "${AWG_CHECKOUT_ROOTS+x}" ]; then read -r -a roots <<<"$AWG_CHECKOUT_ROOTS"
    else roots=("${SCRIPT_DIR:-}" /opt/govless-installer "${HOME:-/root}/goVLESS"); fi
    for root in "${roots[@]}"; do
        [ -n "$root" ] && [ -d "$root/bin" ] || continue
        if ! awg_go_bin >/dev/null && [ -s "$root/bin/amneziawg-go-linux-$arch" ]; then
            cp -f "$root/bin/amneziawg-go-linux-$arch" "$AWG_GO" 2>/dev/null \
                && chmod +x "$AWG_GO" 2>/dev/null && copied=1
        fi
        if ! awg_tool_bin >/dev/null && [ -s "$root/bin/awg-linux-$arch" ]; then
            cp -f "$root/bin/awg-linux-$arch" "$AWG_TOOL" 2>/dev/null \
                && chmod +x "$AWG_TOOL" 2>/dev/null && copied=1
        fi
    done
    [ "$copied" = "1" ]
}

# Pass optional GitHub token via curl -K - stdin so PAT never appears in process argv.
_egr_curl_gh() {
    local tok="${GH_TOKEN:-}"
    if [ -n "$tok" ]; then
        local esc
        esc=$(printf '%s' "$tok" | tr -d '\r\n' | sed 's/\\/\\\\/g; s/"/\\"/g')
        printf 'header = "Authorization: token %s"\n' "$esc" | curl -q -K - "$@"
    else
        curl -q "$@"
    fi
}

egress_ensure_awg() {
    awg_go_bin >/dev/null && awg_tool_bin >/dev/null && return 0
    mkdir -p "$AWG_DIR"; chmod 700 "$AWG_DIR" 2>/dev/null
    local arch raw_arch ref base tmp_go tmp_tool
    raw_arch="${AWG_ARCH:-$(uname -m)}"
    case "$raw_arch" in
        x86_64|amd64)  arch=amd64 ;;
        aarch64|arm64) arch=arm64 ;;
        *)
            echo -e "${RED}$(t egr_awg_dl_fail) (unsupported arch: ${raw_arch})${NC}" >&2
            return 1
            ;;
    esac
    echo -e "${YELLOW}[*] $(t egr_awg_dl)${NC}"

    # Prefer local checkout binaries in bin/ before touching the network.
    if egress_awg_copy_from_checkout "$arch" && awg_go_bin >/dev/null && awg_tool_bin >/dev/null; then
        echo -e "  ${GREEN}✓${NC} $(t egr_awg_local)"
        return 0
    fi

    # Fallback: fetch both binaries from GitHub using curl -K - (never exposing PAT in argv).
    tmp_go="${AWG_GO}.tmp.$$"
    tmp_tool="${AWG_TOOL}.tmp.$$"
    for ref in dev main test; do
        base="https://raw.githubusercontent.com/${AWG_REPO}/${ref}/${AWG_BIN_DIR}"
        rm -f "$tmp_go" "$tmp_tool" 2>/dev/null || true
        if _egr_curl_gh -fsSL --max-time 90 -o "$tmp_go" "$base/amneziawg-go-linux-$arch" 2>/dev/null \
            && [ -s "$tmp_go" ] \
            && _egr_curl_gh -fsSL --max-time 60 -o "$tmp_tool" "$base/awg-linux-$arch" 2>/dev/null \
            && [ -s "$tmp_tool" ]; then
            mv -f "$tmp_go" "$AWG_GO"
            mv -f "$tmp_tool" "$AWG_TOOL"
            chmod +x "$AWG_GO" "$AWG_TOOL" 2>/dev/null || true
            break
        fi
        rm -f "$tmp_go" "$tmp_tool" 2>/dev/null || true
    done
    awg_go_bin >/dev/null && awg_tool_bin >/dev/null && return 0

    echo -e "${RED}$(t egr_awg_dl_fail)${NC}"
    echo -e "${RED}$(tf egr_awg_fail_files "$arch" "$arch")${NC}"
    echo -e "${RED}$(tf egr_awg_fail_dir "${SCRIPT_DIR:-/opt/govless-installer}")${NC}"
    echo -e "${RED}$(t egr_awg_fail_hint)${NC}"
    return 1
}

# Bring up kawg<i> for each awg key (amneziawg-go + awg setconf + fwmark route table);
# tear down kawg interfaces no longer in the pool. Idempotent.
egress_install_awg_unit() {
    local go tool sysd_dir="${EGRESS_SYSTEMD_DIR:-/etc/systemd/system}"
    go=$(awg_go_bin || true); tool=$(awg_tool_bin || true); [ -n "$go" ] || return 0
    mkdir -p "$AWG_DIR" "$sysd_dir" 2>/dev/null || true
    cat > "$AWG_DIR/awg-cfg.sh" <<CFG
#!/bin/bash
set -euo pipefail
iface="\${1:-}"
[ -n "\$iface" ] || { echo "awg-cfg: missing interface" >&2; exit 1; }
n="\${iface#kawg}"
[[ "\$n" =~ ^[0-9]+\$ ]] || { echo "awg-cfg: invalid interface '\$iface'" >&2; exit 1; }
T=\$((256+n)); D="$AWG_DIR"
found=0
for _ in \$(seq 1 20); do
    if ip link show "\$iface" >/dev/null 2>&1; then found=1; break; fi
    sleep 0.25
done
[ "\$found" -eq 1 ] || { echo "awg-cfg: interface \$iface did not appear" >&2; exit 1; }
# Install IPv4 and IPv6 blackhole fallbacks before policy rules so marked packets never leak to main table.
ip route replace blackhole default metric 9999 table "\$T"
while ip rule del fwmark "\$T" table "\$T" 2>/dev/null; do :; done
ip rule add fwmark "\$T" table "\$T"
if ip -6 route replace blackhole default metric 9999 table "\$T" 2>/dev/null; then
    while ip -6 rule del fwmark "\$T" table "\$T" 2>/dev/null; do :; done
    ip -6 rule add fwmark "\$T" table "\$T" 2>/dev/null || true
fi
[ -s "\$D/.\$iface.conf" ] || { echo "awg-cfg: missing config \$D/.\$iface.conf" >&2; exit 1; }
"$tool" setconf "\$iface" "\$D/.\$iface.conf"
addr=\$(tr -d '[:space:]' < "\$D/.\$iface.addr" 2>/dev/null || true)
[ -n "\$addr" ] || { echo "awg-cfg: missing address \$D/.\$iface.addr" >&2; exit 1; }
ip addr replace "\$addr" dev "\$iface"
mtu=\$(tr -d '[:space:]' < "\$D/.\$iface.mtu" 2>/dev/null || true)
case "\$mtu" in
    ''|*[!0-9]*) mtu=1280 ;;
    *)
        mtu=\$((10#\$mtu))
        if [ "\$mtu" -lt 1200 ]; then mtu=1200; elif [ "\$mtu" -gt 1420 ]; then mtu=1420; fi
        ;;
esac
ip link set "\$iface" up mtu "\$mtu"
# Loose rp_filter on the kawg leg overrides strict all.rp_filter=1 (Linux max(all, iface))
# without mutating global net.ipv4.conf.all.rp_filter (QA S-21).
sysctl -qw "net.ipv4.conf.\$iface.rp_filter=2" 2>/dev/null || true
ip route replace default dev "\$iface" metric 100 table "\$T"
CFG
    cat > "$AWG_DIR/awg-decfg.sh" <<DCFG
#!/bin/bash
iface="\${1:-}"; [ -n "\$iface" ] || exit 0
n="\${iface#kawg}"
[[ "\$n" =~ ^[0-9]+\$ ]] || exit 0
T=\$((256+n))
# Keep IPv4 and IPv6 blackholes + fwmark rules during service restarts/failures to prevent leaks to main;
# explicit interface removal (_egress_awg_stop_iface) deletes the rules and flushes table \$T.
ip route del default dev "\$iface" table "\$T" 2>/dev/null || true
ip route replace blackhole default metric 9999 table "\$T" 2>/dev/null || true
ip -6 route del default dev "\$iface" table "\$T" 2>/dev/null || true
ip -6 route replace blackhole default metric 9999 table "\$T" 2>/dev/null || true
exit 0
DCFG
    chmod +x "$AWG_DIR/awg-cfg.sh" "$AWG_DIR/awg-decfg.sh"
    cat > "${sysd_dir}/govless-awg@.service" <<UNIT
[Unit]
Description=goVLESS AmneziaWG egress %i
After=network-online.target
[Service]
Type=forking
ExecStart=$go %i
ExecStartPost=$AWG_DIR/awg-cfg.sh %i
ExecStopPost=$AWG_DIR/awg-decfg.sh %i
Restart=on-failure
RestartSec=2
[Install]
WantedBy=multi-user.target
UNIT
    cat > "${sysd_dir}/govless-awg-reconcile.service" <<RSVC
[Unit]
Description=goVLESS AWG egress reconcile (bring up kawg legs that missed boot)
After=govless-egress.service network-online.target
[Service]
Type=oneshot
ExecStart=/usr/local/bin/govless --egress-awg-up
RSVC
    cat > "${sysd_dir}/govless-awg-reconcile.timer" <<RTMR
[Unit]
Description=goVLESS AWG egress reconcile shortly after boot
[Timer]
OnBootSec=30
[Install]
WantedBy=timers.target
RTMR
    systemctl daemon-reload 2>/dev/null || true
    systemctl enable govless-awg-reconcile.timer >/dev/null 2>&1 || true
}

_egress_awg_all_ifaces() {
    local sysd_dir="${EGRESS_SYSTEMD_DIR:-/etc/systemd/system}" _u _f
    {
        ip -o link show 2>/dev/null | grep -oE 'kawg[0-9]+' || true
        for _u in "${sysd_dir}/multi-user.target.wants"/govless-awg@*.service; do
            [ -e "$_u" ] || [ -L "$_u" ] || continue
            _u="${_u##*govless-awg@}"
            printf '%s\n' "${_u%.service}"
        done
        for _f in "$AWG_DIR"/.kawg*.conf; do
            [ -e "$_f" ] || continue
            _f="${_f##*/.}"
            printf '%s\n' "${_f%.conf}"
        done
        systemctl list-units --all --no-legend 'govless-awg@*.service' 2>/dev/null | grep -oE 'kawg[0-9]+' || true
    } | grep -E '^kawg[0-9]+$' | sort -u || true
}

_egress_awg_seed_blackhole() {
    local mark="$1" table="$2"
    [[ "$mark" =~ ^[0-9]+$ && "$table" =~ ^[0-9]+$ ]] || return 0
    ip route replace blackhole default metric 9999 table "$table" 2>/dev/null || true
    while ip rule del fwmark "$mark" table "$table" 2>/dev/null; do :; done
    ip rule add fwmark "$mark" table "$table" 2>/dev/null || true
    if ip -6 route replace blackhole default metric 9999 table "$table" 2>/dev/null; then
        while ip -6 rule del fwmark "$mark" table "$table" 2>/dev/null; do :; done
        ip -6 rule add fwmark "$mark" table "$table" 2>/dev/null || true
    fi
}

_egress_awg_stop_iface() {
    local i="$1" n T sysd_dir="${EGRESS_SYSTEMD_DIR:-/etc/systemd/system}"
    [[ "$i" =~ ^kawg[0-9]+$ ]] || return 0
    systemctl disable --now "govless-awg@$i" 2>/dev/null || true
    rm -f "${sysd_dir}/multi-user.target.wants/govless-awg@${i}.service" 2>/dev/null || true
    ip link del "$i" 2>/dev/null || true
    # Anchor iface name strictly so stopping kawg1 never kills kawg10..12.
    pkill -f "amneziawg-go ${i}(\$| )" 2>/dev/null || true
    n="${i#kawg}"
    if [[ "$n" =~ ^[0-9]+$ ]]; then
        T=$((256 + n))
        while ip rule del fwmark "$T" table "$T" 2>/dev/null; do :; done
        ip route flush table "$T" 2>/dev/null || true
        while ip -6 rule del fwmark "$T" table "$T" 2>/dev/null; do :; done
        ip -6 route flush table "$T" 2>/dev/null || true
    fi
    rm -f "$AWG_DIR/.$i.conf" "$AWG_DIR/.$i.addr" "$AWG_DIR/.$i.mtu" 2>/dev/null || true
}

egress_awg_sync() {
    if ! egress_pool_has_awg; then
        egress_awg_teardown
        return 0
    fi
    mkdir -p "$AWG_DIR" 2>/dev/null || true
    egress_install_awg_unit
    local want="" idx iface mark table addr host mtu go tool
    go=$(awg_go_bin || true); tool=$(awg_tool_bin || true)
    [ -n "$go" ] && [ -n "$tool" ] || return 0
    while IFS=$'\t' read -r idx iface mark table addr host mtu; do
        [ -z "$iface" ] && continue
        want="$want $iface"
        python3 "$EGRESS_PARSE_PY" awgconf "$idx" < "$EGRESS_UP" > "$AWG_DIR/.$iface.conf" 2>/dev/null || true
        chmod 600 "$AWG_DIR/.$iface.conf" 2>/dev/null || true
        printf '%s\n' "$addr" > "$AWG_DIR/.$iface.addr"
        printf '%s\n' "${mtu:-1280}" > "$AWG_DIR/.$iface.mtu"
        _egress_awg_seed_blackhole "$mark" "$table"
        systemctl enable "govless-awg@${iface}" >/dev/null 2>&1 || true
        systemctl restart "govless-awg@${iface}" 2>/dev/null || true
    done < <(python3 "$EGRESS_PARSE_PY" awglist < "$EGRESS_UP" 2>/dev/null || true)
    local i
    for i in $(_egress_awg_all_ifaces); do
        case " $want " in *" $i "*) : ;; *) _egress_awg_stop_iface "$i" ;; esac
    done
}

egress_awg_up()   { egress_awg_sync; }
egress_awg_teardown() {
    local i sysd_dir="${EGRESS_SYSTEMD_DIR:-/etc/systemd/system}"
    systemctl disable --now govless-awg-reconcile.timer govless-awg-reconcile.service 2>/dev/null || true
    rm -f "${sysd_dir}/timers.target.wants/govless-awg-reconcile.timer" 2>/dev/null || true
    for i in $(_egress_awg_all_ifaces); do
        _egress_awg_stop_iface "$i"
    done
}

# ── Collect vless:// links from input (file / URL / inline string) ──────────
egress_collect_links() {
    local input="$1" raw=""
    egress_ensure_parser
    if [ -f "$input" ]; then
        raw="$(cat "$input")"
    elif printf '%s' "$input" | grep -qiE '^https?://'; then
        echo -e "${YELLOW}[*] $(t egr_fetching)${NC}" >&2
        raw="$(curl -q -fsSL --max-time 25 "$input" 2>/dev/null || true)"
        [ -z "$raw" ] && { echo -e "${RED}$(t egr_fetch_fail)${NC}" >&2; return 1; }
    else
        raw="$input"
    fi
    printf '%s' "$raw" | python3 "$EGRESS_PARSE_PY" extract
}

# ── Rebuild xray config from upstream.txt and (re)start everything ──────────
egress_rebuild() {
    [ -s "$EGRESS_UP" ] || { echo -e "${RED}$(t egr_pool_empty)${NC}"; return 1; }
    egress_ensure_parser
    egress_ensure_xray || echo -e "${YELLOW}$(t egr_xray_fallback)${NC}"
    # xray detects config format by file EXTENSION → temp file must end in .json
    local tmpcfg="$EGRESS_DIR/.config.new.json" cfgbak="" had_cfg=0 skip_awg=0
    local -a parse_args=()
    if egress_pool_has_awg && ! egress_ensure_awg; then
        echo -e "${YELLOW}$(t egr_awg_skip)${NC}"
        if ! grep -qv '^awg://' "$EGRESS_UP" 2>/dev/null; then
            echo -e "${RED}$(t egr_awg_only)${NC}"; return 1
        fi
        parse_args+=(--skip-awg)
        skip_awg=1
    fi
    if ! python3 "$EGRESS_PARSE_PY" config \
            --socks-port "$EGRESS_SOCKS_PORT" --api-port "$EGRESS_API_PORT" \
            --probe "$EGRESS_OBSPROBE" --strategy leastPing --probe-interval 10s \
            --max "$EGRESS_MAX" --mss "$EGRESS_MSS" "${parse_args[@]}" < "$EGRESS_UP" \
            > "$tmpcfg" 2> "$EGRESS_DIR/parse.log"; then
        echo -e "${RED}$(t egr_parse_fail_detail)${NC}"
        sed 's/^/    /' "$EGRESS_DIR/parse.log" >&2; rm -f "$tmpcfg"; return 1
    fi
    if [ -s "$EGRESS_DIR/parse.log" ]; then
        grep '^warn:' "$EGRESS_DIR/parse.log" >&2 || true
    fi
    local xray; xray=$(egress_xray_bin || true)
    if [ -z "$xray" ]; then
        echo -e "${RED}$(t egr_no_xray)${NC}"; rm -f "$tmpcfg"; return 1
    fi
    if ! "$xray" -test -c "$tmpcfg" > "$EGRESS_DIR/test.log" 2>&1; then
        echo -e "${RED}$(t egr_cfg_invalid)${NC}"; tail -3 "$EGRESS_DIR/test.log"; rm -f "$tmpcfg"; return 1
    fi
    if [ -f "$EGRESS_CFG" ]; then
        had_cfg=1
        cfgbak="${EGRESS_CFG}.bak.$$"
        cp -f "$EGRESS_CFG" "$cfgbak"
        chmod 600 "$cfgbak" 2>/dev/null || true
    fi
    mv -f "$tmpcfg" "$EGRESS_CFG"; chmod 600 "$EGRESS_CFG"
    if [ "${GOVLESS_KEEP_OVERRIDE:-0}" != "1" ]; then
        rm -f "$EGRESS_DIR/.override" 2>/dev/null || true   # a pool rebuild clears any prior bo override before restarting xray
    fi
    rm -f "$EGRESS_DIR/.pool.vlessonly" 2>/dev/null || true
    if [ "$skip_awg" = "1" ]; then egress_awg_teardown; else egress_awg_sync; fi
    if ! egress_write_service "$skip_awg"; then
        if [ "$had_cfg" = "1" ] && [ -f "$cfgbak" ]; then
            mv -f "$cfgbak" "$EGRESS_CFG"
            chmod 600 "$EGRESS_CFG" 2>/dev/null || true
        else
            rm -f "$cfgbak" 2>/dev/null || true
        fi
        return 1
    fi
    rm -f "$cfgbak" 2>/dev/null || true
    printf '%s\n' "$EGRESS_PARSER_VER" > "$EGRESS_DIR/.parser_ver"
    chmod 600 "$EGRESS_DIR/.parser_ver" 2>/dev/null || true
    egress_set_bot_proxy "socks5://127.0.0.1:${EGRESS_SOCKS_PORT}"
    if systemctl is-active --quiet govless-bot 2>/dev/null || \
       { systemctl is-enabled --quiet govless-bot 2>/dev/null && grep -qE '^BOT_TOKEN=[^[:space:]]+' "$BOT_ENV" 2>/dev/null; }; then
        _egress_wait_socks_ready || true
        systemctl restart govless-bot 2>/dev/null || true
    fi
    log_info "$(tf egr_log_rebuilt "$(_egr_count)")"
    return 0
}

# ── Reachability test through the egress SOCKS5 (warms the observatory) ─────
egress_test() {
    # The observatory needs several probe cycles + xray startup to elect a live
    # outbound after a (re)build — up to ~60s cold. Keep trying within a 75s
    # window with a spinner instead of a false early failure. HTTP >=100 = OK.
    local code t0=$SECONDS spin='⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏' f=0 j
    while [ $((SECONDS - t0)) -lt 75 ]; do
        code=$(curl -q -s -o /dev/null -w '%{http_code}' --max-time 6 \
            --socks5-hostname "127.0.0.1:${EGRESS_SOCKS_PORT}" "$EGRESS_TESTURL" 2>/dev/null || true)
        code="${code//[^0-9]/}"
        if [ -n "$code" ] && [ "$code" -ge 100 ] 2>/dev/null; then
            if [ -t 2 ]; then printf "\r\033[K" >&2; fi
            echo -e "${GREEN}✓ $(tf egr_test_ok "$code")${NC}"; return 0
        fi
        for j in 1 2 3 4 5 6 7; do
            if [ -t 2 ]; then
                printf "\r\033[K  \033[0;36m%s\033[0m %s \033[2m(%s%s)\033[0m" \
                    "${spin:f++%10:1}" "$(t egr_checking)" "$((SECONDS-t0))" "$(t egr_unit_s)" >&2
            fi
            sleep 0.3
        done
    done
    if [ -t 2 ]; then printf "\r\033[K" >&2; fi
    echo -e "${RED}✗ $(tf egr_test_fail "$EGRESS_SERVICE")${NC}"; return 1
}

# ── Import = REPLACE the whole pool (arg: key / list / subscription) ─────────
egress_import() {
    mkdir -p "$EGRESS_DIR"; chmod 700 "$EGRESS_DIR" 2>/dev/null || true
    local links bak="" had_prev=0 tmp
    links="$(egress_collect_links "$1")" || return 1
    if [ -z "$links" ]; then echo -e "${RED}$(t egr_parse_fail)${NC}"; return 1; fi
    if [ -f "$EGRESS_UP" ]; then
        had_prev=1
        bak="${EGRESS_UP}.bak.$$"
        cp -f "$EGRESS_UP" "$bak"
        chmod 600 "$bak" 2>/dev/null || true
    fi
    tmp="${EGRESS_UP}.new.$$"
    printf '%s\n' "$links" | awk -v m="$EGRESS_MAX" 'NF && ++n<=m' > "$tmp"
    chmod 600 "$tmp" 2>/dev/null || true
    mv -f "$tmp" "$EGRESS_UP"
    if ! egress_rebuild; then
        if [ "$had_prev" = "1" ] && [ -f "$bak" ]; then
            mv -f "$bak" "$EGRESS_UP"
            chmod 600 "$EGRESS_UP" 2>/dev/null || true
        else
            rm -f "$EGRESS_UP" "$bak" 2>/dev/null || true
        fi
        return 1
    fi
    rm -f "$bak" 2>/dev/null || true
    echo -e "${GREEN}$(tf egr_imported "$(_egr_count)")${NC}"
    echo -e "${YELLOW}$(t egr_warming)${NC}"
    sleep 2; egress_test || echo -e "${YELLOW}$(t egr_test_hint)${NC}"
}

# ── Add one (or more) key(s) to the existing pool ───────────────────────────
egress_add_key() {
    mkdir -p "$EGRESS_DIR"; chmod 700 "$EGRESS_DIR" 2>/dev/null || true
    local links bak="" had_prev=0
    links="$(egress_collect_links "$1")" || return 1
    if [ -z "$links" ]; then echo -e "${RED}$(t egr_parse_fail)${NC}"; return 1; fi
    if [ -f "$EGRESS_UP" ]; then
        had_prev=1
        bak="${EGRESS_UP}.bak.$$"
        cp -f "$EGRESS_UP" "$bak"
        chmod 600 "$bak" 2>/dev/null || true
    fi
    touch "$EGRESS_UP"
    local added=0 l
    while IFS= read -r l; do
        [ -z "$l" ] && continue
        grep -qxF "$l" "$EGRESS_UP" 2>/dev/null && continue
        if [ "$(_egr_count)" -ge "$EGRESS_MAX" ]; then echo -e "${YELLOW}$(tf egr_full "$EGRESS_MAX")${NC}"; break; fi
        printf '%s\n' "$l" >> "$EGRESS_UP"; added=$((added+1))
    done <<< "$links"
    chmod 600 "$EGRESS_UP" 2>/dev/null || true
    if [ "$added" -eq 0 ]; then
        if [ "$had_prev" = "0" ]; then rm -f "$EGRESS_UP" 2>/dev/null || true; fi
        rm -f "$bak" 2>/dev/null || true
        echo -e "${YELLOW}$(t egr_add_none)${NC}"
        return 0
    fi
    if ! egress_rebuild; then
        if [ "$had_prev" = "1" ] && [ -f "$bak" ]; then
            mv -f "$bak" "$EGRESS_UP"
            chmod 600 "$EGRESS_UP" 2>/dev/null || true
        else
            rm -f "$EGRESS_UP" "$bak" 2>/dev/null || true
        fi
        return 1
    fi
    rm -f "$bak" 2>/dev/null || true
    echo -e "${GREEN}$(tf egr_added "$added")${NC}"; sleep 2; egress_test || true
}

# ── Remove a key by its list number ─────────────────────────────────────────
egress_remove_key() {
    local idx="$1" total tmp bak
    [ -s "$EGRESS_UP" ] || { echo -e "${RED}$(t egr_no_keys_yet)${NC}"; return 1; }
    total=$(_egr_count)
    { [[ "$idx" =~ ^[0-9]+$ ]] && [ "$idx" -ge 1 ] && [ "$idx" -le "$total" ]; } \
        || { echo -e "${RED}$(t egr_bad_index)${NC}"; return 1; }
    bak="${EGRESS_UP}.bak.$$"
    cp -f "$EGRESS_UP" "$bak"
    chmod 600 "$bak" 2>/dev/null || true
    tmp="${EGRESS_UP}.tmp.$$"
    awk -v d="$idx" 'NF{n++; if(n!=d) print}' "$EGRESS_UP" > "$tmp"
    chmod 600 "$tmp" 2>/dev/null || true
    mv -f "$tmp" "$EGRESS_UP"
    if [ ! -s "$EGRESS_UP" ]; then
        rm -f "$bak" 2>/dev/null || true
        echo -e "${YELLOW}$(t egr_now_empty)${NC}"
        egress_disable
        return 0
    fi
    if ! egress_rebuild; then
        mv -f "$bak" "$EGRESS_UP"
        chmod 600 "$EGRESS_UP" 2>/dev/null || true
        return 1
    fi
    rm -f "$bak" 2>/dev/null || true
    echo -e "${GREEN}$(t egr_removed)${NC}"
    return 0
}

# ── List the pool, marking the active key ───────────────────────────────────
egress_list() {
    egress_ensure_parser
    [ -s "$EGRESS_UP" ] || { echo -e "${YELLOW}$(t egr_no_keys)${NC}"; return 0; }
    local active; active="$(egress_active_index || true)"
    echo ""; echo -e "  ${BOLD}$(t egr_list_title)${NC}"
    local i=0 name host sec net mark
    while IFS=$'\t' read -r name host sec net; do
        i=$((i+1))
        if [ "$i" = "$active" ]; then mark="${GREEN}★${NC}"; else mark=" "; fi
        printf "  %b %2d) %s  %-21s %s/%s\n" "$mark" "$i" "$(_egr_pad "$name" 18)" "$host" "$sec" "$net"
    done < <(python3 "$EGRESS_PARSE_PY" list < "$EGRESS_UP")
    echo ""
}

_egress_remove_units() {
    local sysd_dir="${EGRESS_SYSTEMD_DIR:-/etc/systemd/system}"
    systemctl disable --now "${EGRESS_SERVICE}" 2>/dev/null || true
    rm -f "${sysd_dir}/${EGRESS_SERVICE}.service" \
          "${sysd_dir}/multi-user.target.wants/${EGRESS_SERVICE}.service" \
          "${EGRESS_DIR}/apply-override.sh" "${EGRESS_DIR}/.override" 2>/dev/null || true
    egress_probe_remove
    egress_awg_teardown
    rm -f "${sysd_dir}/govless-awg@.service" \
          "${sysd_dir}/govless-awg-reconcile.service" \
          "${sysd_dir}/govless-awg-reconcile.timer" \
          "${sysd_dir}/timers.target.wants/govless-awg-reconcile.timer" 2>/dev/null || true
    systemctl daemon-reload 2>/dev/null || true
    systemctl reset-failed "${EGRESS_SERVICE}.service" \
        "${EGRESS_PROBE_SVC}.service" "${EGRESS_PROBE_SVC}.timer" \
        govless-awg-reconcile.service govless-awg-reconcile.timer \
        'govless-awg@*.service' 2>/dev/null || true
}

# ── Full uninstall helper (tears down all egress/AWG units, timers, rules, and files) ──
egress_uninstall_all() {
    _egress_remove_units
    rm -f "${EGRESS_DIR}/apply-override.sh" "${EGRESS_DIR}/.override" 2>/dev/null || true
    rm -rf "$EGRESS_DIR" 2>/dev/null || true
}

# ── Turn the egress off (back to direct) ────────────────────────────────────
egress_disable() {
    _egress_remove_units
    rm -f "${EGRESS_DIR}/apply-override.sh" "${EGRESS_DIR}/.override" 2>/dev/null || true
    egress_set_bot_proxy ""
    # Бот перечитает bot.env без прокси; упавший из-за прокси — поднимется.
    # Выключенного/ненастроенного бота не трогаем.
    if systemctl is-active --quiet govless-bot 2>/dev/null || \
       { systemctl is-enabled --quiet govless-bot 2>/dev/null && grep -qE '^BOT_TOKEN=[^[:space:]]+' "$BOT_ENV" 2>/dev/null; }; then
        systemctl restart govless-bot 2>/dev/null || true
    fi
    echo -e "${GREEN}$(t egr_disabled)${NC}"
    log_info "$(t egr_log_disabled)"
}

# ── Text status (CLI) ────────────────────────────────────────────────────────
egress_status() {
    local BOT_PROXY=""
    if [ -r "$BOT_ENV" ]; then
        BOT_PROXY=$(grep -E '^BOT_PROXY=' "$BOT_ENV" 2>/dev/null | tail -n1 | cut -d= -f2- || true)
    fi
    local active nkeys act
    active=$(systemctl is-active "${EGRESS_SERVICE}" 2>/dev/null || true)
    [ -n "$active" ] || active="inactive"
    nkeys=$(_egr_count); act="$(egress_active_index || true)"
    echo -e "  $(t egr_st_service): ${YELLOW}${active}${NC}   $(t egr_st_keys): ${YELLOW}${nkeys}${NC}   SOCKS5: 127.0.0.1:${EGRESS_SOCKS_PORT}"
    if [ -n "$act" ]; then echo -e "  $(t egr_st_active): ${GREEN}#${act}${NC}"; fi
    echo -e "  BOT_PROXY: ${YELLOW}${BOT_PROXY:-$(t egr_st_none)}${NC}"
    if [ "$active" = "active" ]; then
        local ip; ip=$(curl -q -s --max-time 8 --socks5-hostname "127.0.0.1:${EGRESS_SOCKS_PORT}" https://api.ipify.org 2>/dev/null || true)
        echo -e "  $(t egr_st_extip): ${GREEN}${ip:-—}${NC}"
    fi
}

# ── Dashboard helpers ───────────────────────────────────────────────────────
egress_human() {
    awk -v b="${1:-0}" 'BEGIN{u[0]="B";u[1]="KB";u[2]="MB";u[3]="GB";u[4]="TB";i=0;
        while(b>=1024 && i<4){b/=1024;i++}
        if(i==0) printf "%d %s", b, u[i]; else printf "%.1f %s", b, u[i]}'
}

egress_ping_ms() {
    local r code tapp ttot t
    r=$(curl -q -s -o /dev/null -w '%{http_code} %{time_appconnect} %{time_total}' --max-time 2 \
        --socks5-hostname "127.0.0.1:${EGRESS_SOCKS_PORT}" "$EGRESS_TESTURL" 2>/dev/null) || true
    set -- $r; code="${1:-000}"; tapp="${2:-0}"; ttot="${3:-0}"
    t="$tapp"; awk -v x="$tapp" 'BEGIN{exit !(x>0)}' || t="$ttot"
    if awk -v x="$tapp" 'BEGIN{exit !(x>0)}' || { [ -n "$code" ] && [ "$code" != "000" ]; }; then
        awk -v t="$t" 'BEGIN{printf "%.0f", (t>0?t:0)*1000}'
    else
        echo "—"
    fi
}

egress_traffic() {
    local xray; xray=$(egress_xray_bin) || { echo "0 0"; return; }
    systemctl is-active --quiet "$EGRESS_SERVICE" 2>/dev/null || { echo "0 0"; return; }
    "$xray" api statsquery --server="127.0.0.1:${EGRESS_API_PORT}" -timeout 3 \
        -pattern "inbound>>>socks-in" 2>/dev/null | python3 -c '
import sys, json
up = dn = 0
try:
    d = json.load(sys.stdin)
    for s in d.get("stat", []):
        n = s.get("name", "")
        if n.endswith("uplink"): up = s.get("value", 0)
        elif n.endswith("downlink"): dn = s.get("value", 0)
except Exception:
    pass
print(up, dn)' 2>/dev/null || echo "0 0"
}

# Per-key latency: 5 TCP connects, ignore the first 2 (warm-up), average last 3.
egress_key_ping() {
    local host="$1" port="$2" i rc t0 t1 sum=0 cnt=0 fails=0
    for i in 1 2 3 4 5; do
        t0=$(date +%s%N)
        if timeout 1.5 bash -c 'exec 3<>/dev/tcp/"$1"/"$2"' _ "$host" "$port" 2>/dev/null; then
            rc=0
        else
            rc=$?
        fi
        t1=$(date +%s%N)
        [ "$rc" -ne 0 ] && fails=$((fails + 1))
        if [ "$i" -eq 2 ] && [ "$fails" -eq 2 ]; then echo "—"; return 0; fi
        if [ "$i" -ge 3 ]; then
            if [ "$rc" -ne 0 ]; then echo "—"; return 0; fi
            sum=$(( sum + (t1 - t0) / 1000000 )); cnt=$((cnt + 1))
        fi
    done
    if [ "$cnt" -gt 0 ]; then echo "$((sum / cnt))"; else echo "—"; fi
}

# Alternate-screen + cursor hide (flicker-free, htop-like)
egress_alt_enter() { tput smcup 2>/dev/null || printf '\033[?1049h'; }
egress_alt_leave() { tput rmcup 2>/dev/null || printf '\033[?1049l'; }
egress_cur_hide()  { tput civis 2>/dev/null || printf '\033[?25l'; }
egress_cur_show()  { tput cnorm 2>/dev/null || printf '\033[?25h'; }

# Manually pin / unpin which key is active (balancer override via `xray api bo`)
egress_set_active() {
    local idx="$1" xray n
    n=$(_egr_count)
    [[ "$idx" =~ ^[0-9]+$ ]] && [ "$idx" -ge 1 ] && [ "$idx" -le "${n:-0}" ] || return 1
    if [ "$n" -le 1 ] || ! grep -q '"bot-bal"' "$EGRESS_CFG" 2>/dev/null; then
        rm -f "${EGRESS_DIR}/.override" 2>/dev/null || true
        return 0
    fi
    xray=$(egress_xray_bin) || return 1
    if "$xray" api bo --server="127.0.0.1:${EGRESS_API_PORT}" -b bot-bal "out_${idx}" >/dev/null 2>&1; then
        printf '%s\n' "$idx" > "${EGRESS_DIR}/.override"
        chmod 600 "${EGRESS_DIR}/.override" 2>/dev/null || true
        return 0
    fi
    return 1
}
egress_set_auto() {
    local xray
    rm -f "${EGRESS_DIR}/.override" 2>/dev/null || true
    [ "$(_egr_count)" -le 1 ] && return 0
    xray=$(egress_xray_bin) || return 0
    "$xray" api bo --server="127.0.0.1:${EGRESS_API_PORT}" -b bot-bal -r >/dev/null 2>&1 || true
    return 0
}

# ── Measure all dynamic values into globals (so arrow nav stays instant) ─────
declare -gA EGR_PING
EGR_OPING=""; EGR_UP=0; EGR_DN=0; EGR_ACTIVE=""; EGR_ST="off"; EGR_L30="—"; EGR_L5="—"; EGR_L15="—"; EGR_L60="—"
_egr_measure() {
    case "$(systemctl is-active "$EGRESS_SERVICE" 2>/dev/null || true)" in
        active) EGR_ST="on" ;;
        activating|deactivating|reloading) EGR_ST="warm" ;;
        *) EGR_ST="off" ;;
    esac
    EGR_ACTIVE=$(egress_active_index || true)
    if [ -z "$EGR_ACTIVE" ] && [ "$(_egr_count)" -ge 1 ]; then EGR_ACTIVE=1; fi
    EGR_OPING=$(egress_ping_ms)
    read -r EGR_UP EGR_DN < <(egress_traffic) || { EGR_UP=0; EGR_DN=0; }
    unset EGR_PING; declare -gA EGR_PING
    local i=0 name host sec net hp h p
    while IFS=$'\t' read -r name host sec net; do
        i=$((i+1)); hp="$host"; p="${hp##*:}"; h="${hp%:*}"
        h="${h#\[}"; h="${h%\]}"
        if [[ "$sec" == amnezia* ]]; then EGR_PING[$i]=$(awg_ping_ms "$h"); else EGR_PING[$i]=$(egress_key_ping "$h" "$p"); fi
    done < <(python3 "$EGRESS_PARSE_PY" list < "$EGRESS_UP")
    EGR_L30=$(egress_loss_pct 30); EGR_L5=$(egress_loss_pct 300); EGR_L15=$(egress_loss_pct 900); EGR_L60=$(egress_loss_pct 3600)
}

# Left-pad a string to a DISPLAY width (UTF-8 aware: Cyrillic counts as 1, not 2
# bytes) so the columns line up regardless of name script. Needs a UTF-8 locale,
# which egress_menu sets.
_egr_pad() { local s="$1" w="$2" l=${#1}; [ "$l" -gt "$w" ] && { s="${1:0:$w}"; l="$w"; }; printf '%s%*s' "$s" "$((w-l))" ''; }

# ── Paint from cached values (home + overwrite; selected row highlighted) ────
_egr_paint() {
    local sel="$1" live="$2"
    printf '\033[H'
    echo -e "  ${BOLD}${GREEN}$(t egr_title)${NC}\033[K"
    local stcol mode
    case "$EGR_ST" in
        on)   stcol="${GREEN}● $(t egr_dash_on)${NC}" ;;
        warm) stcol="${CYAN}◐ $(t egr_dash_warm)${NC}" ;;
        *)    stcol="${YELLOW}○ $(t egr_dash_off)${NC}" ;;
    esac
    if [ -s "${EGRESS_DIR}/.override" ]; then mode="${YELLOW}$(t egr_mode_manual)${NC}"; else mode="${DIM}$(t egr_mode_auto)${NC}"; fi
    echo -e "  $(t egr_dash_status): ${stcol}   Telegram API: ${EGR_OPING} ms   ↑ $(egress_human "$EGR_UP")  ↓ $(egress_human "$EGR_DN")   ${mode}\033[K"
    local lc="${GREEN}" l3n="${EGR_L30%\%}"
    if [ "$EGR_L30" = "—" ]; then lc="${DIM}"
    elif awk -v x="$l3n" 'BEGIN{exit !(x>=5)}' 2>/dev/null; then lc="${RED}"
    elif awk -v x="$l3n" 'BEGIN{exit !(x>=1)}' 2>/dev/null; then lc="${YELLOW}"; fi
    echo -e "  ${DIM}$(t egr_loss)${NC} ${lc}30$(t egr_unit_s) ${EGR_L30}${NC} · 5$(t egr_unit_m) ${EGR_L5} · 15$(t egr_unit_m) ${EGR_L15} · 60$(t egr_unit_m) ${EGR_L60}\033[K"
    echo -e "  ${DIM}──────────────────────────────────────────────${NC}\033[K"
    echo -e "  ${BOLD}$(t egr_list_title)${NC} ${DIM}($(t egr_ping_col))${NC}\033[K"
    local i=0 name host sec net kp mark m
    while IFS=$'\t' read -r name host sec net; do
        i=$((i+1))
        kp="${EGR_PING[$i]:-—}"; [ "$kp" != "—" ] && kp="${kp} ms"
        if [ "$i" = "$sel" ]; then
            if [ "$i" = "$EGR_ACTIVE" ]; then m="★"; else m=" "; fi
            printf " \033[7m %s %2d) %s  %-21s %-16s %s \033[0m\033[K\n" "$m" "$i" "$(_egr_pad "$name" 18)" "$host" "$sec/$net" "$kp"
        else
            if [ "$i" = "$EGR_ACTIVE" ]; then mark="${GREEN}★${NC}"; else mark=" "; fi
            printf "  %b %2d) %s  %-21s %-16s %s\033[K\n" "$mark" "$i" "$(_egr_pad "$name" 18)" "$host" "$sec/$net" "$kp"
        fi
    done < <(python3 "$EGRESS_PARSE_PY" list < "$EGRESS_UP")
    echo -e "  ${DIM}──────────────────────────────────────────────${NC}\033[K"
    _egr_bar "$live"
    printf '\033[J'
}

# htop-style function-key action bar
_egr_bar() {
    local live="$1" p
    [ "$live" = "1" ] && p="$(t egr_pause)" || p="$(t egr_resume)"
    echo -e "  \033[7m F2 \033[0m $(t egr_add)  \033[7m F3 \033[0m $(t egr_remove)  \033[7m F6 \033[0m $(t egr_setactive)  \033[7m F7 \033[0m $(t egr_auto)  \033[7m F10 \033[0m $(t egr_quit)\033[K"
    echo -e "  ${DIM}$(t egr_navhint): ↑/↓ · F4 ${p} · F5 $(t egr_refresh)${NC}\033[K"
    echo -e "  ${DIM}$(t egr_enterhint)${NC}\033[K"
}

# Read one keypress: F1-F12, UP/DOWN/LEFT/RIGHT, a literal char, ESC, __timeout__, __eof__.
egress_readkey() {
    local to="$1" k="" k2="" k3="" seq="" c="" _rc=0
    IFS= read -rsn1 -t "$to" k || _rc=$?
    if [ "$_rc" -ne 0 ]; then
        if [ "$_rc" -gt 128 ]; then echo "__timeout__"; else echo "__eof__"; fi
        return 0
    fi
    if [ -z "$k" ]; then echo "ENTER"; return; fi
    if [ "$k" != $'\033' ]; then echo "$k"; return; fi
    IFS= read -rsn1 -t 0.06 k2 || { echo "ESC"; return; }
    case "$k2" in
        O)  IFS= read -rsn1 -t 0.06 k3 || true
            case "$k3" in P) echo F1;; Q) echo F2;; R) echo F3;; S) echo F4;; *) echo ESC;; esac ;;
        "[") seq=""
            while IFS= read -rsn1 -t 0.06 c; do seq+="$c"; [[ "$c" =~ [A-Z~] ]] && break; done
            case "$seq" in
                A) echo UP;; B) echo DOWN;; C) echo RIGHT;; D) echo LEFT;;
                "11~"|P) echo F1;; "12~"|Q) echo F2;; "13~"|R) echo F3;; "14~"|S) echo F4;;
                "15~") echo F5;; "17~") echo F6;; "18~") echo F7;; "19~") echo F8;;
                "20~") echo F9;; "21~") echo F10;; "23~") echo F11;; "24~") echo F12;;
                *) echo ESC;; esac ;;
        *) echo ESC ;;
    esac
}

# ── Active-key REAL traffic-loss probe (kernel retrans bytes, bg timer) ─────────────
# host:port of the upstream the balancer/route is actually using.
egress_active_endpoint() {
    local idx key hp host port
    idx=$(egress_active_index 2>/dev/null || true); [ -z "$idx" ] && idx=1
    key=$(sed -n "${idx}p" "$EGRESS_UP" 2>/dev/null || true)
    [ -z "$key" ] && key=$(sed -n '1p' "$EGRESS_UP" 2>/dev/null || true)
    case "$key" in awg://*|"") return 1 ;; esac   # AWG endpoint is UDP; loss-probe (TCP retrans) does not apply
    hp="${key#*@}"; hp="${hp%%\?*}"; hp="${hp%%#*}"; [ -z "$hp" ] && return 1
    case "$hp" in
        '['*']:'*) host="${hp#\[}"; port="${host##*\]:}"; host="${host%%\]*}" ;;
        '['*']')   host="${hp#\[}"; host="${host%\]}"; port="443" ;;
        *:*)       host="${hp%:*}"; port="${hp##*:}" ;;
        *)         host="$hp"; port="443" ;;
    esac
    [ -n "$host" ] && [ -n "$port" ] || return 1
    echo "$host $port"
}

# One sample: ping the active node; append "epoch sent recv" to the ring log.
# If the node blocks ICMP entirely but its TCP port is reachable, record it as
# no-loss (we can't measure ICMP loss, so don't report a false 100%).
egress_probe_sample() {
    [ -s "$EGRESS_UP" ] || return 0
    # Pick what to measure by the ACTIVE key's type:
    #  VLESS -> TCP retrans to the node (dst node-ip);
    #  AWG   -> the tunnelled TCP to Telegram egresses via the kawg interface, so
    #           its source IP is the kawg address -> measure retrans on (src kawg-ip).
    local idx key filter
    idx=$(egress_active_index 2>/dev/null || true); [[ "$idx" =~ ^[0-9]+$ ]] || idx=1
    key=$(sed -n "${idx}p" "$EGRESS_UP" 2>/dev/null || true)
    if [ "${key:0:6}" = "awg://" ]; then
        local sip=""
        if [ -s "$AWG_DIR/.kawg${idx}.addr" ]; then
            sip=$(awk -F/ 'NR==1{gsub(/[[:space:]]/,"",$1); print $1; exit}' "$AWG_DIR/.kawg${idx}.addr" 2>/dev/null || true)
        fi
        if [ -z "$sip" ]; then
            sip=$(python3 "$EGRESS_PARSE_PY" awglist < "$EGRESS_UP" 2>/dev/null | awk -v i="$idx" '$1==i{split($5,a,"/");print a[1];exit}') || sip=""
        fi
        sip="${sip#\[}"; sip="${sip%\]}"
        [ -z "$sip" ] && return 0
        if [[ "$sip" == *:* ]]; then filter="src [${sip}]"; else filter="src ${sip}"; fi
    else
        local hp host_ip; hp="${key#*@}"; hp="${hp%%\?*}"; hp="${hp%%#*}"; [ -z "$hp" ] && return 0
        case "$hp" in
            '['*']:'*) host_ip="${hp#\[}"; host_ip="${host_ip%%\]*}" ;;
            '['*']')   host_ip="${hp#\[}"; host_ip="${host_ip%\]}" ;;
            *)         host_ip="${hp%%:*}" ;;
        esac
        [ -z "$host_ip" ] && return 0
        if [[ "$host_ip" == *:* ]]; then filter="dst [${host_ip}]"; else filter="dst ${host_ip}"; fi
    fi
    local snap="$EGRESS_DIR/.lossnap" now; now=$(date +%s)
    # Real traffic loss = retrans/sent over the interval, measured passively.
    { ss -tinO "$filter" 2>/dev/null || true; } | awk -v snap="$snap" -v now="$now" -v lf="$EGRESS_LOSS" '
      BEGIN{ while((getline l < snap)>0){ split(l,a," "); ps[a[1]]=a[2]; pr[a[1]]=a[3] } close(snap) }
      {
        laddr=$4; np=split(laddr,b,":"); port=b[np]
        s=0; r=0
        if(match($0,/bytes_sent:[0-9]+/))    s=substr($0,RSTART+11,RLENGTH-11)
        if(match($0,/bytes_retrans:[0-9]+/)) r=substr($0,RSTART+14,RLENGTH-14)
        if(port ~ /^[0-9]+$/){ cs[port]=s; cr[port]=r }
      }
      END{
        ds=0; dr=0
        for(pp in cs){ if(pp in ps){ x=cs[pp]-ps[pp]; y=cr[pp]-pr[pp]; if(x>0)ds+=x; if(y>0)dr+=y } }
        out=""; for(pp in cs){ out=out pp" "cs[pp]" "cr[pp]"\n" }
        printf "%s", out > snap
        printf "%s %d %d\n", now, ds, dr >> lf
      }'
    tail -n 400 "$EGRESS_LOSS" > "${EGRESS_LOSS}.tmp.$$" 2>/dev/null && mv -f "${EGRESS_LOSS}.tmp.$$" "$EGRESS_LOSS"
}

# Loss % over the last <window> seconds → "X.X%" or "—" if no samples yet.
egress_loss_pct() {
    local win="$1" cutoff; cutoff=$(( $(date +%s) - win ))
    [ -s "$EGRESS_LOSS" ] || { echo "—"; return; }
    awk -v c="$cutoff" '$1>=c{s+=$2; r+=$3} END{ if(s>0) printf "%.1f%%", r/s*100; else printf "—" }' "$EGRESS_LOSS" 2>/dev/null
}

# Write lightweight standalone probe binary (avoids sourcing 11 installer libs every 15s).
egress_write_probe_bin() {
    local probe_bin="${EGRESS_PROBE_BIN:-/usr/local/bin/govless-egress-probe}" xray
    xray=$(egress_xray_bin 2>/dev/null || echo "$EGRESS_XRAY")
    mkdir -p "$(dirname "$probe_bin")" 2>/dev/null || true
    cat > "$probe_bin" <<PROBE
#!/usr/bin/env bash
set -u
EGRESS_DIR="\${EGRESS_DIR:-${EGRESS_DIR}}"
EGRESS_UP="\${EGRESS_UP:-\$EGRESS_DIR/upstream.txt}"
EGRESS_CFG="\${EGRESS_CFG:-\$EGRESS_DIR/config.json}"
EGRESS_LOSS="\${EGRESS_LOSS:-\$EGRESS_DIR/loss.log}"
EGRESS_PARSE_PY="\${EGRESS_PARSE_PY:-\$EGRESS_DIR/egress_parse.py}"
EGRESS_SERVICE="\${EGRESS_SERVICE:-${EGRESS_SERVICE}}"
EGRESS_API_PORT="\${EGRESS_API_PORT:-${EGRESS_API_PORT}}"
EGRESS_XRAY="\${EGRESS_XRAY:-${xray}}"
AWG_DIR="\$EGRESS_DIR/awg"

[ -s "\$EGRESS_UP" ] || exit 0
systemctl is-active --quiet "\$EGRESS_SERVICE" 2>/dev/null || exit 0

_find_xray() {
    [ -x "\$EGRESS_XRAY" ] && { echo "\$EGRESS_XRAY"; return 0; }
    local c
    for c in /usr/local/bin/xray /usr/bin/xray /usr/local/x-ui/bin/xray-*; do
        [ -x "\$c" ] && { echo "\$c"; return 0; }
    done
    return 1
}

n=\$(grep -c . "\$EGRESS_UP" 2>/dev/null || true); n="\${n:-0}"
idx=""
if [ "\$n" -le 1 ] || ! grep -q '"bot-bal"' "\$EGRESS_CFG" 2>/dev/null; then
    idx=\$(sed -n 's/.*"outboundTag":[[:space:]]*"out_\\([0-9][0-9]*\\)".*/\\1/p' "\$EGRESS_CFG" 2>/dev/null | tail -n1 || true)
else
    xray=\$(_find_xray 2>/dev/null || true)
    if [ -n "\$xray" ]; then
        idx=\$("\$xray" api bi --server="127.0.0.1:\${EGRESS_API_PORT}" -timeout 3 bot-bal 2>/dev/null \\
            | awk '/Selecting Override:/{getline; if(match(\$0,/out_[0-9]+/)){s=substr(\$0,RSTART,RLENGTH); gsub(/[^0-9]/,"",s); if(s!=""){print s; exit}} next}
                   /Selects:/{getline; if(match(\$0,/out_[0-9]+/)){s=substr(\$0,RSTART,RLENGTH); gsub(/[^0-9]/,"",s); print s; exit}}' || true)
    fi
fi
[[ "\$idx" =~ ^[0-9]+\$ ]] || idx=1
key=\$(sed -n "\${idx}p" "\$EGRESS_UP" 2>/dev/null || true)
[ -n "\$key" ] || exit 0

filter=""
if [ "\${key:0:6}" = "awg://" ]; then
    sip=""
    if [ -s "\$AWG_DIR/.kawg\${idx}.addr" ]; then
        sip=\$(awk -F/ 'NR==1{gsub(/[[:space:]]/,"",\$1); print \$1; exit}' "\$AWG_DIR/.kawg\${idx}.addr" 2>/dev/null || true)
    fi
    if [ -z "\$sip" ] && [ -f "\$EGRESS_PARSE_PY" ]; then
        sip=\$(python3 "\$EGRESS_PARSE_PY" awglist < "\$EGRESS_UP" 2>/dev/null | awk -v i="\$idx" '\$1==i{split(\$5,a,"/");print a[1];exit}' || true)
    fi
    sip="\${sip#\\[}"; sip="\${sip%\\]}"
    [ -n "\$sip" ] || exit 0
    if [[ "\$sip" == *:* ]]; then filter="src [\${sip}]"; else filter="src \${sip}"; fi
else
    hp="\${key#*@}"; hp="\${hp%%\\?*}"; hp="\${hp%%#*}"
    [ -n "\$hp" ] || exit 0
    case "\$hp" in
        '['*']:'*) host_ip="\${hp#\\[}"; host_ip="\${host_ip%%\\]*}" ;;
        '['*']')   host_ip="\${hp#\\[}"; host_ip="\${host_ip%\\]}" ;;
        *)         host_ip="\${hp%%:*}" ;;
    esac
    [ -n "\$host_ip" ] || exit 0
    if [[ "\$host_ip" == *:* ]]; then filter="dst [\${host_ip}]"; else filter="dst \${host_ip}"; fi
fi

snap="\$EGRESS_DIR/.lossnap"
now=\$(date +%s)
{ ss -tinO "\$filter" 2>/dev/null || true; } | awk -v snap="\$snap" -v now="\$now" -v lf="\$EGRESS_LOSS" '
  BEGIN{ while((getline l < snap)>0){ split(l,a," "); ps[a[1]]=a[2]; pr[a[1]]=a[3] } close(snap) }
  {
    laddr=\$4; np=split(laddr,b,":"); port=b[np]
    s=0; r=0
    if(match(\$0,/bytes_sent:[0-9]+/))    s=substr(\$0,RSTART+11,RLENGTH-11)
    if(match(\$0,/bytes_retrans:[0-9]+/)) r=substr(\$0,RSTART+14,RLENGTH-14)
    if(port ~ /^[0-9]+\$/){ cs[port]=s; cr[port]=r }
  }
  END{
    ds=0; dr=0
    for(pp in cs){ if(pp in ps){ x=cs[pp]-ps[pp]; y=cr[pp]-pr[pp]; if(x>0)ds+=x; if(y>0)dr+=y } }
    out=""; for(pp in cs){ out=out pp" "cs[pp]" "cr[pp]"\\n" }
    printf "%s", out > snap
    printf "%s %d %d\\n", now, ds, dr >> lf
  }'
tail -n 400 "\$EGRESS_LOSS" > "\${EGRESS_LOSS}.tmp.\$\$" 2>/dev/null && mv -f "\${EGRESS_LOSS}.tmp.\$\$" "\$EGRESS_LOSS"
PROBE
    chmod 0755 "$probe_bin" 2>/dev/null || true
}

# Install / remove the systemd timer that samples loss every 15s.
egress_probe_install() {
    local sysd_dir="${EGRESS_SYSTEMD_DIR:-/etc/systemd/system}"
    local probe_bin="${EGRESS_PROBE_BIN:-/usr/local/bin/govless-egress-probe}"
    mkdir -p "$sysd_dir" 2>/dev/null || true
    egress_write_probe_bin
    cat > "${sysd_dir}/${EGRESS_PROBE_SVC}.service" <<U
[Unit]
Description=goVLESS egress active-key loss probe
[Service]
Type=oneshot
LogLevelMax=warning
ExecStart=${probe_bin}
U
    cat > "${sysd_dir}/${EGRESS_PROBE_SVC}.timer" <<U
[Unit]
Description=goVLESS egress loss probe (every 15s)
[Timer]
OnBootSec=20
OnUnitActiveSec=15s
AccuracySec=2s
[Install]
WantedBy=timers.target
U
    systemctl daemon-reload
    systemctl enable --now "${EGRESS_PROBE_SVC}.timer" >/dev/null 2>&1 || true
}
egress_probe_remove() {
    local sysd_dir="${EGRESS_SYSTEMD_DIR:-/etc/systemd/system}"
    local probe_bin="${EGRESS_PROBE_BIN:-/usr/local/bin/govless-egress-probe}"
    # Timer first (no new runs), then the in-flight oneshot: a probe that is
    # still running would recreate $EGRESS_LOSS / .lossnap after the rm below.
    systemctl disable --now "${EGRESS_PROBE_SVC}.timer" 2>/dev/null || true
    systemctl stop "${EGRESS_PROBE_SVC}.service" 2>/dev/null || true
    rm -f "${sysd_dir}/${EGRESS_PROBE_SVC}.service" \
          "${sysd_dir}/${EGRESS_PROBE_SVC}.timer" \
          "${sysd_dir}/timers.target.wants/${EGRESS_PROBE_SVC}.timer" \
          "$probe_bin" "$EGRESS_LOSS" "$EGRESS_DIR/.lossnap" 2>/dev/null || true
    systemctl daemon-reload 2>/dev/null || true
    systemctl reset-failed "${EGRESS_PROBE_SVC}.service" "${EGRESS_PROBE_SVC}.timer" 2>/dev/null || true
}

# ── Live htop-style dashboard: ↑/↓ select a key, F-keys act on it ────────────
# ICMP latency to an AWG endpoint host (ms) or "—" (IPv4 & IPv6 capable)
awg_ping_ms() {
    local h="${1:-}" r
    h="${h#\[}"; h="${h%\]}"
    [ -n "$h" ] || { echo "—"; return 0; }
    r=$(ping -c1 -W1 -- "$h" 2>/dev/null | grep -oE 'time=[0-9.]+' | head -1 | cut -d= -f2 || true)
    [ -n "$r" ] && printf '%.0f\n' "$r" || echo "—"
}

# Mini-instruction: which formats the import accepts and how to paste.
egress_paste_prompt() {
    echo -e "  ${BOLD}$(t egr_fmt_title)${NC}"
    echo -e "    ${CYAN}$(_egr_pad "vless://…" 19)${NC}— $(t egr_fmt_vless)"
    echo -e "    ${CYAN}$(_egr_pad "$(t egr_fmt_sub_label)" 19)${NC}— $(t egr_fmt_sub)"
    echo -e "    ${CYAN}$(_egr_pad "AmneziaWG vpn://…" 19)${NC}— $(t egr_fmt_awg_vpn)"
    echo -e "    ${CYAN}$(_egr_pad "AmneziaWG .conf" 19)${NC}— $(t egr_fmt_awg_conf)"
    echo -e "  ${DIM}$(t egr_paste_pre) ${NC}${WHITE}Enter${NC}${DIM}$(t egr_paste_post)${NC}"
}
# Read a multi-line paste from the terminal until a lone "." or EOF.
egress_read_paste() {
    # Submit on Enter. The first line blocks for input; any extra lines of a
    # multi-line paste (AmneziaWG .conf) are captured because they arrive within
    # ~0.5s — then it auto-submits. No "." / Ctrl-D needed (but "." still ends it).
    local line buf=""
    IFS= read -r line || return
    buf="$line"$'\n'
    while IFS= read -r -t 0.5 line; do [ "$line" = "." ] && break; buf+="$line"$'\n'; done
    printf '%s' "$buf"
}
egress_add_interactive() {
    egress_paste_prompt
    local s; s="$(egress_read_paste || true)"
    if [ -n "$(printf '%s' "$s" | tr -d '[:space:]')" ]; then
        egress_add_key "$s" || true
    else
        echo -e "  ${DIM}$(t egr_paste_empty)${NC}"
    fi
}

_egr_tty_restore() { egress_cur_show 2>/dev/null || true; egress_alt_leave 2>/dev/null || true; }

# Determine whether an existing egress setup needs a one-time self-heal rebuild.
# Gates tcpKeepAliveInterval/tcpMaxSeg on VLESS presence and checks .parser_ver
# so AWG-only configs never trigger an infinite rebuild loop.
_egr_needs_selfheal() {
    [ -s "$EGRESS_UP" ] || return 1
    [ -x "$EGRESS_XRAY" ] || return 0
    [ -s "$EGRESS_CFG" ] || return 0
    [ "$(cat "$EGRESS_DIR/.parser_ver" 2>/dev/null || true)" = "$EGRESS_PARSER_VER" ] || return 0
    if grep -qE '"protocol":[[:space:]]*"vless"' "$EGRESS_CFG" 2>/dev/null; then
        grep -q 'tcpKeepAliveInterval' "$EGRESS_CFG" 2>/dev/null || return 0
        if [ "${EGRESS_MSS:-0}" -gt 0 ] 2>/dev/null; then
            grep -q 'tcpMaxSeg' "$EGRESS_CFG" 2>/dev/null || return 0
        fi
    fi
    if [ "$(_egr_count)" -le 1 ] && grep -q '"bot-bal"' "$EGRESS_CFG" 2>/dev/null; then
        return 0
    fi
    return 1
}

_EGR_PREV_EXIT_TRAP=""
_EGR_PREV_EXIT_CMD=""
_egr_capture_trap() {
    [ "${1:-}" = "--" ] && shift
    _EGR_PREV_EXIT_CMD="${1:-}"
}
_egr_exit_handler() {
    _egr_tty_restore
    if [ -n "${_EGR_PREV_EXIT_CMD:-}" ]; then
        eval "${_EGR_PREV_EXIT_CMD}"
    fi
}
_egr_return_handler() {
    [ "${FUNCNAME[1]:-}" = "egress_menu" ] || return 0
    _egr_tty_restore
    if [ -n "${_EGR_PREV_EXIT_TRAP:-}" ]; then
        eval "${_EGR_PREV_EXIT_TRAP}"
    else
        trap - EXIT
    fi
    trap - RETURN
}

egress_menu() {
    if [[ "${LC_ALL:-}" != *UTF-8* && "${LC_ALL:-}" != *utf8* ]]; then
        local _l=""
        _l=$(awk 'tolower($0) ~ /^(c|en_us)\.utf-?8$/ {print; exit}' <<<"$(locale -a 2>/dev/null || true)" 2>/dev/null || true)
        if [ -n "$_l" ]; then export LC_ALL="$_l"; fi
    fi
    egress_ensure_parser
    # Self-heal upgraded installs once (auto-migrates older PARSER_VER / legacy configs).
    if _egr_needs_selfheal; then
        echo -e "${YELLOW}[*] $(t egr_selfheal)${NC}"
        GOVLESS_KEEP_OVERRIDE=1 egress_rebuild >/dev/null 2>&1 || true
    fi
    local interval="${EGRESS_REFRESH:-2}" N s="" key="" live=1 sel=1
    _EGR_PREV_EXIT_TRAP=$(trap -p EXIT || true)
    _EGR_PREV_EXIT_CMD=""
    if [ -n "$_EGR_PREV_EXIT_TRAP" ]; then
        eval "_egr_capture_trap ${_EGR_PREV_EXIT_TRAP#trap }"
    fi
    egress_alt_enter; egress_cur_hide
    trap '_egr_exit_handler' EXIT
    trap '_egr_return_handler' RETURN

    # empty-pool screen — only "add" until there's at least one key
    while [ "$(_egr_count)" -lt 1 ]; do
        egress_cur_hide; printf '\033[H'
        echo -e "  ${BOLD}${GREEN}$(t egr_title)${NC}\033[K"
        echo -e "  ${DIM}$(t egr_no_keys)${NC}\033[K"; echo -e "\033[K"
        echo -e "  \033[7m F2 \033[0m $(t egr_add)   \033[7m F10 \033[0m $(t egr_quit)\033[K"
        echo -e "  ${DIM}$(t egr_keyhint_empty)${NC}\033[K"; printf '\033[J'
        key=$(egress_readkey 3600)
        case "$key" in
            F2|2|a|A) egress_alt_leave; egress_cur_show
                      egress_add_interactive; echo -ne "  $(t egr_enter_back) "; read -r || return 0; egress_alt_enter ;;
            F10|0|q|Q|__eof__) return 0 ;;
        esac
    done

    # Instant first paint: status + loss windows are cheap (local), so the menu
    # appears immediately; the slower probes (ping/traffic) fill in on the next tick.
    if systemctl is-active --quiet "$EGRESS_SERVICE" 2>/dev/null; then EGR_ST="on"; else EGR_ST="off"; fi
    EGR_L30=$(egress_loss_pct 30); EGR_L5=$(egress_loss_pct 300); EGR_L15=$(egress_loss_pct 900); EGR_L60=$(egress_loss_pct 3600)
    EGR_ACTIVE=$(egress_active_index || true)
    if [ -z "$EGR_ACTIVE" ] && [ "$(_egr_count)" -ge 1 ]; then EGR_ACTIVE=1; fi
    if [ -n "$EGR_ACTIVE" ]; then sel="$EGR_ACTIVE"; fi
    egress_cur_hide; _egr_paint "$sel" "$live"
    _egr_measure
    while true; do
        N=$(_egr_count)
        [ "${N:-0}" -lt 1 ] && return 0
        if [ "$sel" -gt "$N" ]; then sel="$N"; fi
        if [ "$sel" -lt 1 ]; then sel=1; fi
        egress_cur_hide
        _egr_paint "$sel" "$live"
        if [ "$live" = "1" ]; then key=$(egress_readkey "$interval"); else key=$(egress_readkey 3600); fi
        case "$key" in
            __timeout__) _egr_measure ;;
            UP|k|K)   sel=$((sel-1)); if [ "$sel" -lt 1 ]; then sel=1; fi ;;
            DOWN|j|J) sel=$((sel+1)); if [ "$sel" -gt "$N" ]; then sel="$N"; fi ;;
            F2|2|a|A) egress_alt_leave; egress_cur_show
                      egress_add_interactive; echo -ne "  $(t egr_enter_back) "; read -r || true; egress_alt_enter; _egr_measure ;;
            F3|3|d|D) egress_alt_leave; egress_cur_show
                      printf "  %s " "$(tf egr_del_confirm "$sel")"; s=""; read -r s || true
                      if [ "$s" = "1" ]; then egress_remove_key "$sel" || true; echo -ne "  $(t egr_enter_back) "; read -r || true; fi
                      egress_alt_enter; _egr_measure ;;
            F6|6|ENTER)
                if egress_set_active "$sel"; then
                    EGR_ACTIVE="$sel"
                else
                    EGR_ACTIVE=$(egress_active_index || true)
                    if [ -z "$EGR_ACTIVE" ] && [ "$(_egr_count)" -ge 1 ]; then EGR_ACTIVE=1; fi
                fi
                ;;
            F7|7) egress_set_auto || true; EGR_ACTIVE=$(egress_active_index || true); if [ -z "$EGR_ACTIVE" ] && [ "$(_egr_count)" -ge 1 ]; then EGR_ACTIVE=1; fi ;;
            F4|4|p|P) if [ "$live" = "1" ]; then live=0; else live=1; fi ;;
            F5|5|r|R) _egr_measure ;;
            F10|0|q|Q|__eof__) return 0 ;;
            *) : ;;
        esac
    done
}
