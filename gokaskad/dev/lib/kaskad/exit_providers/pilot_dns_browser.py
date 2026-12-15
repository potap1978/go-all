"""Single-use WHMCS DNSManager2 create form. Runs only in the private browser worker."""
import contextlib
import ipaddress
import json
import os
from pathlib import Path
import pwd
import re
import resource
import sys
import tempfile
import time
from urllib.parse import parse_qsl, urlsplit

if "b" not in globals():
    from . import browser as b, workspace as ws
    from .interactive import _Window, _AEZA_STATE

_ROOT = "https://my.adminvps.ru/index.php?m=DNSManager2"
_AJAX = _ROOT + "&json=1&mg-page=dashboard"
_EDIT = _ROOT + "&mg-action=editZone&zone_id="
_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")


def _fields(body):
    pairs = parse_qsl(body, keep_blank_values=True, strict_parsing=True, max_num_fields=40)
    # WHMCS serializes two unused, empty fields for the IP range selector.
    pairs = [(k, v) for k, v in pairs if (k, v) != ("ip_from_block", "")]
    fields = dict(pairs)
    if len(fields) != len(pairs) or not fields.get("mg-action"):
        return {}
    return fields


class _DNS(_Window):
    zone_id = ""
    permit = False
    sent = False

    def allow(self, req, kind):
        url = req["url"]
        if req["method"] == "GET":
            if kind == "Document":
                return url == _ROOT or bool(self.zone_id and url == _EDIT + self.zone_id)
            parsed = urlsplit(url)
            return (parsed.scheme == "https" and parsed.netloc == "my.adminvps.ru"
                    and kind in ("Script", "Stylesheet", "Font", "Image") and
                    parsed.path.endswith((".js", ".css", ".woff2", ".woff", ".png", ".svg", ".jpg", ".gif")))
        if req["method"] != "POST" or url != _AJAX or kind != "XHR" or not self.zone_id:
            return False
        data = _fields(req.get("postData", ""))
        if data.get("zone_id") != self.zone_id:
            return False
        action = data.pop("mg-action")
        if action == "addRecord":
            return all(k == "zone_id" or re.fullmatch(r"records\[([A-Z]+|total)\]", k)
                       and v.isdigit() for k, v in data.items())
        if action == "getRecordRdata":
            if data.get("name") == "":
                data.pop("name")
            return data.get("type") == "A" and set(data) <= {"zone_id", "ip", "ttl", "type"}
        if action != "addRecordSave" or self.sent or not self.permit:
            return False
        if data != {"zone_id": self.zone_id, "name": self.label, "type": "A", "ttl": "300",
                    "field[address]": self.host, "ip": self.selected}:
            return False
        self.sent = True
        return True

    def event(self, msg):
        if msg.get("method") != "Fetch.requestPaused" or msg.get("sessionId") != self.session:
            return
        p = msg["params"]
        try:
            allowed = self.allow(p["request"], p["resourceType"])
        except (KeyError, TypeError, ValueError):
            allowed = False
        if allowed:
            self.post("Fetch.continueRequest", requestId=p["requestId"])
        else:
            self.post("Fetch.failRequest", requestId=p["requestId"], errorReason="BlockedByClient")

    def read(self, js):
        values = json.dumps([self.label, self.zone, self.host, self.zone_id])
        return self.inspect("(([label,zone,host,zid])=>{" + js + "})(" + values + ")")

    def until(self, js):
        for _ in range(80):
            result = self.read(js)
            if result:
                return result
            time.sleep(.18)
        raise b._Stop("unavailable")


class _DNSTabs(ws._Tabs):
    def attach(self, target, site, url):
        super().attach(target, site, url)
        self.p.call("Fetch.enable", patterns=[{"urlPattern": "*"}])


_ZONE = r"""
const entries=[...document.querySelectorAll('a.mg-ca-zone')].filter(a=>a.innerText.trim()===zone);
if(entries.length!==1)return;
const a=entries[0].closest('li')?.querySelector('i.fa-edit')?.closest('a');
return a?.href;
"""
_RECORDS = r"""
if(![...document.querySelectorAll('h1')].some(e=>e.innerText.trim()===zone) ||
   !document.querySelector('[data-act="addRecord"]') || document.readyState!=='complete')return;
const rows=[...document.querySelectorAll('tr.record')];
if(!rows.length || document.querySelectorAll('input[name$="[name]"][name^="record["]').length!==rows.length)return;
const matches=[];
for(const row of rows){
 const name=row.querySelector('input[name$="[name]"]')?.value?.trim()?.toLowerCase().replace(/\.$/,'');
 if(!name)return;
 if(name==='*'||name==='*.'+zone)return 'conflict';
 if(name===label||name===label+'.'+zone)matches.push(row);
}
if(!matches.length)return 'free';
return matches.length===1 && matches[0].querySelector('input[name$="[type]"]')?.value==='A' &&
 matches[0].querySelector('input[name$="[field][address]"]')?.value===host?'exists':'conflict';
"""
_FORM = r"""
const m=document.querySelector('.modal.in');
if(!m || m.querySelector('[name="zone_id"]')?.value!==zid ||
   m.querySelector('select[name="type"]')?.value!=='A')return;
for(const [name,value] of [['name',label],['field[address]',host],['ttl','300']]){
 const field=m.querySelector('input[name="'+name+'"]');
 if(!field?.offsetWidth || field.disabled || field.readOnly)return;
 if(field.value!==value){field.value=value; field.dispatchEvent(new Event('input',{bubbles:true}));}
 if(field.value!==value||!field.checkValidity())return;
}
const btn=m.querySelector('button[data-act="addRecordSave"]');
if(!btn?.offsetWidth||btn.disabled)return;
"""


def _prepare(p, tabs):
    tabs.add("adminvps", url=_ROOT)
    link = p.until(_ZONE)
    if not p.inspect(ws._SIGNED) or not link.startswith(_EDIT) or not re.fullmatch(r"[1-9][0-9]{0,14}", link[len(_EDIT):]):
        raise b._Stop("blocked")
    p.zone_id = link[len(_EDIT):]
    if not tabs.navigate(link):
        raise b._Stop("blocked")
    state = p.until(_RECORDS)
    if not p.inspect(ws._SIGNED) or p.inspect("location.href") != link:
        raise b._Stop("blocked")
    if state != "free":
        return state
    p.read("document.querySelector('button[data-act=addRecord]').click()")
    p.until("""if(document.querySelector('.modal.in select[name=type] option[value=A]')){
          window.jQuery('.modal.in select[name=type]').select2('open');return true;}""")
    p.until("""const a=[...document.querySelectorAll('.select2-result-label')].find(e=>e.innerText.trim()==='A');
          if(!a)return;
          for(const k of ['mousemove','mousedown','mouseup','click'])a.dispatchEvent(new MouseEvent(k,{bubbles:true}));
          return true;""")
    p.until(_FORM + "return true;")
    p.selected = p.read("return document.querySelector('.modal.in select[name=ip]')?.value;")
    if p.read(_RECORDS) != "free":
        raise b._Stop("blocked")
    print("ready", flush=True)
    if sys.stdin.buffer.readline(16) != b"create\n":
        return "stopped"
    if p.inspect("location.href") != link or not p.inspect(ws._SIGNED) or p.read(_RECORDS) != "free":
        raise b._Stop("blocked")
    p.permit = True
    if not p.read(_FORM + "btn.click();return true;"):
        raise b._Stop("blocked")
    for _ in range(90):
        time.sleep(.2)
        if p.read(_RECORDS) == "exists" and p.sent:
            return "created"
    return "pending"


def main():
    os.umask(0o077)
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    try:
        provider, profile = sys.argv[1:]
        b._checked(provider, profile, "login", True)
        domain, host = json.loads(sys.stdin.buffer.readline(512))
        ip = ipaddress.IPv4Address(host)
        if (not os.geteuid() or provider != "adminvps" or profile == "review_guest"
                or not ip.is_global or ip.is_multicast or ip.is_reserved or str(ip) != host
                or domain.count(".") < 2 or not all(_LABEL.fullmatch(s) for s in domain.split("."))):
            raise b._Stop("blocked")
        home = pwd.getpwuid(os.geteuid()).pw_dir
        with contextlib.ExitStack() as stack:
            stack.enter_context(b._slot(home))
            tmp = stack.enter_context(tempfile.TemporaryDirectory(dir=home))
            ch = stack.enter_context(b._chrome(tmp, False, signin=True, aeza_page=True, workspace=True))
            p = _DNS(*ch, b._Gate(Path(tmp), "login", provider), time.monotonic()+135)
            p.label, p.zone = domain.split(".", 1)
            p.host = host
            tabs = _DNSTabs(p, provider, profile, stack, home, _AEZA_STATE)
            print(_prepare(p, tabs), flush=True)
    except Exception:
        print("unavailable", flush=True)
