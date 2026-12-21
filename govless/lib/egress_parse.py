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
