"""Offline WHMCS fixtures. Chromium sees only synthetic accounts and an in-memory transport."""
from email.message import Message
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from urllib.parse import parse_qsl, urlencode

from kaskad.exit_providers import browser as b, whmcs_order as w

NAME = "k3-0123456789ab.example.com"
TOKEN = "a" * 32
LABEL = "Виртуальный сервер: Promo (Россия)"
ADMIN = '''<div class="product clearfix" id="product1">
<header><span id="product1-name">{label}</span></header>
<p><strong>Процессор - </strong>1*3600 МГц<br><strong>Память - </strong>2000 МБ<br><strong>Диск - </strong>30 ГБ</p>
<footer><div class="product-pricing">Начиная от<br><span class="price">{amount}</span><br>ежемесячно</div>
<a href="/cart.php?a=add&amp;pid=470" id="product1-order-button">Order</a></footer></div>'''
CLOUD = '''<div class="package " id="product1">
<h3 class="package-name">{label}</h3>
<div class="package-price"><div class="price ">{amount}<span class="price-cycle">/мес</span></div></div>
<div class="package-footer"><a href="/cart.php?a=add&amp;pid=470" id="product1-order-button">Order</a></div></div>'''
CONFIG = '''<form id="frmConfigureProduct"><p class="product-title">{label}</p>
<input type=hidden name=token value="{token}"><input type=hidden name=i value=0>
<input type=hidden name=configure value=true><input name=hostname>
<select name=billingcycle><option value=annually>Annual</option><option value=monthly>Monthly</option></select>
<div class="form-group"><label for="inputConfigOption1">Операционная система</label>
<select name="configoption[1]"><option value=88>Ubuntu 22.04</option><option value=89>Ubuntu 24.04 LTS</option></select></div>
<div class="form-group"><label for="inputConfigOption2">Еженедельный бэкап</label>
<select name="configoption[2]"><option value=91>Daily</option><option value=92>Без бэкапов</option></select></div>
{password}<button>Continue</button></form>'''
CART = '''<div class="view-cart-items"><div class=item>
<span class=item-title>{label}<a href="/cart.php?a=confproduct&amp;i=0">Edit</a></span>
<span class=item-domain>{name}</span><small>OS: Ubuntu 24.04</small>
<div class=item-price><span>{amount}</span><span class=cycle>ежемесячно</span></div>
</div></div><span id=recurring><span id=recurringMonthly><span class=cost>{amount}</span></span>
<span id=recurringAnnually style="display:none"><span class=cost></span></span></span>
<span id=totalDueToday>{amount}</span><a id=checkout href="/cart.php?a=checkout&amp;e=false">Go</a>'''
CHECKOUT = '''<form method=post action="/cart.php?a=checkout" id=frmCheckout>
<input type=hidden name=token value="{token}"><input type=hidden name=checkout value=true>
<input type=hidden name=custtype value=existing><strong id=totalCartPrice>{amount}</strong>
<div id=applyCreditContainer><label><input type=radio name=applycredit value=1>
<span id=spanFullCredit>Cover {amount} in full</span><span id=spanUseCredit class=w-hidden>Part only</span></label></div>
<input type=radio name=paymentmethod value=card checked><input type=checkbox name=accepttos>
<button type=submit id=btnCompleteOrder>Finish</button></form>'''
SERVICE = '''<tr><td data-type=service data-element-id="{id}" data-domain="{name}"></td>
<td><strong>{label}</strong><a>{name}</a></td>
<td data-order="{price}">{amount}<br>ежемесячно</td><td><span class="status status-active">Active</span></td>
<td><a href="clientarea.php?action=productdetails&amp;id={id}">Manage</a></td></tr>'''
DETAIL = '''<div class="product-status-active"></div><div id="domain">
<div class=row><strong>Hostname</strong><div class=text-left>{name}</div></div>
<div class=row><strong>Primary IP</strong><div class=text-left>1.1.1.1</div></div></div>
<div data-service-id="999"><input type=password readonly id=servicePassword value="unrelated"></div>
<div data-service-id="99"><input type=password readonly id=servicePassword value="synthetic-only"></div>'''


class _Transport:
    """Synthetic TLS response, no sockets. Record only request paths and privacy-safe checks."""
    def __init__(self, provider, scenario=""):
        self.provider, self.scenario = provider, scenario
        self.price, self.currency = ("349.00", "RUB") if provider == "adminvps" else ("18.99", "BYN")
        if scenario.startswith("native_promo"):
            self.price = "499.00"
        amount = self.price + (" руб." if provider == "adminvps" else " BYN")
        self.params = dict(label=LABEL, token=TOKEN, amount=amount, name=NAME, price=self.price)
        self.paths, self.views = [], []
        self.configured = self.approved = False
        self.generated = None
        self.charges = 0

    def request(self, method, path, body, headers):
        self.paths.append((method, path))
        self.status = 200
        self.headers = Message()
        self.headers["Content-Type"] = "text/html"
        html = self.serve(method, path, dict(parse_qsl((body or b"").decode(), keep_blank_values=True)))
        self.data = (('<a href="/logout">Logout</a><script>fetch("/not-allowed")</script>' + html)
                     if html else "").encode()

    def redirect(self, dest):
        self.status = 302
        self.headers["Location"] = dest
        return ""

    def serve(self, method, path, form):
        if path == w._ROOT:
            page = ADMIN if self.provider == "adminvps" else CLOUD
            if self.scenario == "native_ram_mix":
                lite = page.replace("2000 МБ", "1000 МБ").replace("product1", "product2").replace("470", "471")
                page = lite + page
            elif self.scenario in ("native_ram_low", "native_recover_low"):
                page = page.replace("2000 МБ", "1000 МБ")
            elif self.scenario == "native_ram_missing":
                page = page.replace("2000 МБ", "")
            elif self.scenario == "native_ram_double":
                page = page.replace("2000 МБ", "2000 МБ RAM 4 GB")
            return '<div id=products>' + page.format(**self.params) + '</div>'
        if path == w._INVOICES:
            return ('<table><tr><td class="status-paid"><a href="/viewinvoice.php?id=777">777</a></td>'
                    f'<td>{self.price} RUB</td></tr></table>')
        if path == "/viewinvoice.php?id=777":
            name = NAME + ".invalid" if self.scenario.endswith("badname") else NAME
            amount = "29.00" if self.scenario.endswith("badprice") else self.price
            state = "unpaid" if self.scenario.endswith("unpaid") else "paid"
            return (f'<div class="invoice-status"><span class="{state}"></span></div>'
                    f'<table><tr><td>{LABEL} {name}</td><td>{amount} RUB</td></tr></table>')
        if path == w._SERVICES:
            existing = SERVICE.format(**dict(self.params, name="old.example.org"), id="80")
            if self.charges:
                existing += SERVICE.format(**self.params, id="80" if self.scenario == "old" else "99")
            if self.scenario.startswith("native"):
                def service(sid, name):
                    other = "81" if self.scenario == "native_links" else sid
                    title = self.params["label"]
                    return (f'<tr><td><strong>{title}</strong><br><a>{name}</a></td>'
                            f'<td data-order="{self.price}">{self.price} руб.<br>ежемесячно</td>'
                            f'<td><span class="status status-active">OK</span></td>'
                            f'<td><a href="/clientarea.php?action=productdetails&amp;id={sid}">Manage</a></td>'
                            f'<td><a href="clientarea.php?action=productdetails&amp;id={other}">View</a></td></tr>')
                existing = service("80", "old.example.org")
                if self.charges or self.scenario.startswith("native_recover"):
                    existing += service("99", NAME)
            return '<table id=tableServicesList><tbody>' + existing + '</tbody></table>'
        if path == w._CART:
            if not self.configured and (self.scenario.startswith("native_resume") or self.scenario == "cloud_resume"):
                item = CART.format(**self.params)
                return item.replace(NAME, "other.example.org") if self.scenario == "native_resume_wrong" else item
            if not self.configured:
                return '<div class=view-cart-empty></div>' if self.scenario != "occupied" else CART.format(**self.params)
            html = CART.format(**self.params)
            if self.scenario == "mutate" and self.approved:
                return html.replace("24.04", "22.04")
            if self.scenario == "annual":
                return html.replace('style="display:none"', '')
            if self.scenario == "renew" and self.approved:
                return html.replace('class=cost>' + self.price, 'class=cost>999.00')
            if self.scenario == "extra":
                return html * 2
            return html
        if path == "/cart.php?a=add&pid=470":
            return self.redirect(w._CONFIG)
        if path == w._CONFIG:
            password = '<input type=password name=rootpw>' if self.provider == "adminvps" else ""
            html = CONFIG.format(**self.params, password=password)
            if self.scenario.startswith("native"):
                amt = "449.00" if self.scenario == "native_price" else self.price
                html = html.replace('<p class="product-title">' + LABEL + '</p>', '').replace(
                    '>Monthly</option>', f'>{amt} руб. ежемесячно</option>')
                html = html.replace('Еженедельный бэкап', 'Настройте резервное копирование перед созданием')
                html = html.replace('<button>Continue', (
                    '<div class="form-group"><label for="opt19">Дополнительный IPv4 адрес</label>'
                    '<input type="text" id="opt19" name="configoption[19]" value="3"></div>'
                    '<div class="form-group"><label for="opt76">DDos защита на уровне L7+CDN</label>'
                    '<select name="configoption[76]"><option value="466">300.00 руб.</option>'
                    '<option value="467">Не подключено</option></select></div><button>Continue'))
            if self.scenario.startswith("native_promo"):
                backup = "1 копия (бесплатно)" if self.scenario != "native_promo_paid" else "1 копия 90.00 руб."
                traffic = "Не выбрано" if self.scenario != "native_promo_extra" else "Трафик 1TB 100.00 руб."
                html = html.replace("Без бэкапов", backup).replace("<button>Continue", (
                    '<div class="form-group"><label for="bit">Защита сервера Bitninja</label>'
                    '<select name="configoption[77]"><option value="111">Антивирус 949.00 руб.</option>'
                    '<option value="112">Не выбрано</option></select></div>'
                    '<div class="form-group"><label for="traffic">Трафик</label>'
                    '<select name="configoption[78]"><option value="122">Трафик 2TB 200.00 руб.</option>'
                    f'<option value="121">{traffic}</option></select></div><button>Continue'))
            if self.scenario.startswith("native_resume") or self.scenario == "cloud_resume":
                html = html.replace('input name=hostname', f'input name=hostname value="{NAME}"')
            return html
        if method == "POST" and path == "/cart.php":
            self.generated = form.pop("rootpw", "")
            if self.scenario.startswith("native_promo"):
                if form.pop("configoption[77]") != "112" or form.pop("configoption[78]") != "121":
                    raise AssertionError("paid antivirus or traffic")
            if self.scenario.startswith("native"):
                if form.pop("configoption[19]") != "0" or form.pop("configoption[76]") != "467":
                    raise AssertionError("paid extra")
            self.configured = form == {"ajax": "1", "a": "confproduct", "token": TOKEN, "i": "0", "configure": "true",
                                       "hostname": NAME, "billingcycle": "monthly", "configoption[1]": "89",
                                       "configoption[2]": "92"}
            return "" if self.configured else "invalid"
        if path == w._CHECKOUT + "&e=false":
            result = CHECKOUT.format(**self.params)
            if self.scenario.startswith("native_resume"):
                owner = "90" if self.scenario == "native_resume_owner" and self.approved else "77"
                result = result.replace("name=checkout", "name=submit").replace(
                    '<label><input type=radio name=applycredit',
                    f'<input name=account_id type=radio value="{owner}" checked><input type=radio name=account_id value="new">'
                    '<label id=labelUseCreditOnCheckout><input type=radio id=useCreditOnCheckout checked name=applycredit')
                result = result.replace("Cover " + self.params["amount"] + " in full", "Я хочу оплатить данный счет с баланса")
                result = result.replace('type=radio name=paymentmethod value=card checked',
                                        'type=hidden name=paymentmethod value=paymaster_ng_direct>'
                                        '<input type=radio name=ccinfo value=new checked><input type=checkbox name=nostore checked')
                if self.scenario == "native_resume_stored":
                    result = result.replace('name=ccinfo value=new', 'name=ccinfo value=existing')
                if self.scenario == "native_resume_partial":
                    result = result.replace("id=spanUseCredit class=w-hidden", "id=spanUseCredit")
            if self.scenario == "zero":
                return result.replace("applyCreditContainer", "noBalance")
            if self.scenario == "partial":
                return result.replace('id=spanFullCredit', 'id=spanFullCredit class=w-hidden')
            if self.approved and self.scenario == "price":
                return result.replace(self.price, "120.00")
            return result
        if path == w._CHECKOUT and method == "POST":
            self.charges += 1
            if self.scenario.startswith("native_resume"):
                if form.get("applycredit") != "1" or form.get("ccinfo") != "new" or form.get("nostore") != "1":
                    raise AssertionError("missing credit or storage safeguards")
                if set(form).intersection({"saveCard", "paymaster_sbp_recurring", "ccnumber"}):
                    raise AssertionError("unexpected card input")
            if not self.approved or form != w._purchase(TOKEN, "77" if self.scenario.startswith("native_resume") else None):
                raise AssertionError("bad confirmation")
            if self.scenario == "timeout":
                raise TimeoutError
            return self.redirect(w._DONE)
        if path == w._DONE:
            return '<div class="order-confirmation">Order <span>111</span></div>'
        if path == "/clientarea.php?action=productdetails&id=99":
            if self.scenario.startswith("native_recover"):
                password = '<input type=hidden id=rootpassword-hidden value="synthetic-only">'
                second = password.replace("synthetic", "different") if self.scenario.endswith("mismatch") else password
                name = NAME if not self.scenario.endswith("wrong") else "other.example.org"
                return (password + '<div id=domain><strong>' + name + '</strong>' + second +
                        '<span id=solus-primary-ip>1.1.1.1</span></div>')
            return DETAIL.format(**self.params)
        raise AssertionError("unapproved fixture endpoint")

    def getresponse(self):
        return self

    def read(self, count):
        return self.data[:count]

    def getheader(self, name, default=None):
        return self.headers.get(name, default)

    def close(self):
        pass


class _CouponTransport(_Transport):
    def __init__(self, provider, scenario):
        super().__init__(provider, scenario)
        self.uses = 0
        self.first, self.saving = ("139.60", "209.40") if provider == "adminvps" else ("7.60", "11.39")

    def serve(self, method, path, form):
        scenario = self.scenario
        if method == "POST" and path == w._CART:
            self.uses += 1
            if (self.approved or self.uses > 1 or not self.configured
                    or form != dict(token=TOKEN, promocode="OFF60", validatepromo="Apply")):
                raise AssertionError("unexpected promo request")
            if scenario == "redirect":
                return self.redirect(w._CART)
        if path == w._SERVICES and scenario.startswith("recover_"):
            self.charges = 1
            html = super().serve(method, path, form)
            self.charges = 0
            return html
        html = super().serve(method, path, form)
        amount = self.params["amount"]
        first = amount.replace(self.price, self.first)
        saving = amount.replace(self.price, self.saving)
        if scenario == "native_recover_bill_offer" and path in (w._INVOICES, "/viewinvoice.php?id=777"):
            return html.replace(self.price, self.first)
        if path == w._CHECKOUT + "&e=false" and scenario not in ("rejected", "native_resume_unavailable"):
            if scenario == "hidden_checkout":
                html = html.replace("id=totalCartPrice", "id=totalCartPrice hidden")
            return html if scenario == "full_checkout" else html.replace(amount, first)
        if path != w._CART or (not self.configured and not scenario.startswith("native_resume")):
            return html
        promo = (f'<section id="applyPromo"><form method="post" action="/cart.php?a=view">'
                 f'<input type=hidden name=token value="{TOKEN}"><input type=text name=promocode>'
                 '<button type=submit name=validatepromo value=Apply>Use</button></form></section>')
        html += f'<span id=subtotal>{amount}</span>'
        if scenario == "malicious_form":
            return html + promo.replace("<button", "<input type=hidden name=checkout value=yes><button")
        if scenario == "rejected" and self.uses:
            denial = '<div class="alert-danger">Этот код скидки только для новых клиентов.</div>'
            return html + promo + ("" if self.approved else denial)
        if ((not self.uses and scenario not in ("existing", "native_resume_offer")) or scenario == "echo"
                or (self.approved and scenario == "removed")):
            return html + promo
        if scenario == "wrong_currency":
            saving = self.saving + " USD"
        if scenario == "wrong_discount":
            saving = "10.00 RUB"
        if scenario == "changed_renewal" and self.approved:
            html = html.replace("class=cost>" + amount, "class=cost>" + first)
        if scenario == "wrong_total":
            first = "1.00 RUB"
        if scenario == "foreign_item":
            html = html.replace(NAME, "other.example.com")
        html = html.replace("id=totalDueToday>" + amount, "id=totalDueToday>" + first)
        code = "OTHER" if scenario == "other_code" else "OFF60"
        applied = (f'<section id=applyPromo><div class=view-cart-promotion-code>{code} - 60% first month</div>'
                   '<a href="/cart.php?a=removepromo">Remove</a></section>'
                   f'<div id=orderSummary><span id=discount>-{saving}</span></div>')
        if scenario == "ambiguous":
            applied += '<div class="alert-danger">Invalid coupon</div>'
        if scenario == "recurring_discount":
            applied = applied.replace("60% first month", "60% recurring")
        if scenario == "invisible_discount":
            applied = applied.replace("id=discount", 'id=discount style="visibility:hidden"')
        if scenario == "wrong_percent":
            applied = applied.replace("60% first month", "50% first month")
        if scenario == "hidden_subtotal":
            html = html.replace("id=subtotal", 'id=subtotal style="opacity:0"')
        return html + applied


class TestPolicy(unittest.TestCase):
    def test_bad_name_account_provider_no_session_traffic(self):
        with patch.object(b, "_connect") as conn:
            for provider, account, name in (("aeza", "home", NAME), ("adminvps", "review_guest", NAME),
                                            ("cloudvps", "home", "example.com"), ("adminvps", "../x", NAME)):
                with self.assertRaises(b._Stop):
                    w.run(provider, account, name, None, None, None)
            conn.assert_not_called()

    def test_promo_permit_is_single_use_and_never_inherits_approval(self):
        with tempfile.TemporaryDirectory() as home, patch.object(b, "_connect") as connect:
            gate = w._Gate(Path(home), "adminvps", "home", None)
            form = dict(token=TOKEN, promocode="OFF60", validatepromo="Apply")
            gate.stage, gate.configured, gate.added = "cart", True, True
            with self.assertRaises(b._Stop):
                gate.permit(w._CART, form)
            gate.coupon_form = dict(form)
            for extra in (dict(promocode="OTHER"), dict(checkout="true"), dict(paymentmethod="stored")):
                with self.assertRaises(b._Stop):
                    gate.permit(w._CART, dict(form, **extra))
            gate.resume = True
            with self.assertRaises(b._Stop):
                gate.permit(w._CART, form)
            gate.resume = False
            gate.permit(w._CART, form)
            with self.assertRaises(b._Stop):
                gate.fetch(dict(method="POST", url=gate.origin + w._CART,
                                postData=urlencode(form) + "&checkout=1"), "Document", 1)
            gate.coupon_form = dict(form)
            with self.assertRaises(b._Stop):
                gate.permit(w._CART, form)
            self.assertFalse(gate.approved or gate.committed)
            connect.assert_not_called()

    def test_one_time_permit_rejects_injected_fields_redirects_and_gateways(self):
        with tempfile.TemporaryDirectory() as home, patch.object(b, "_connect") as conn:
            gate = w._Gate(Path(home), "adminvps", "home", None)
            form = w._purchase(TOKEN)
            for path in ("/clientarea.php?action=addfunds", w._DONE, "/cart.php?a=add&pid=1&qty=2",
                         "/clientarea.php?action=productdetails&id=99"):
                with self.assertRaises(b._Stop):
                    gate.permit(path)
            with self.assertRaises(b._Stop):
                gate.permit(w._CHECKOUT, form)
            gate.added = True
            gate.hostname = NAME
            with self.assertRaises(b._Stop):
                gate.permit("/cart.php", dict(ajax="1", a="confproduct", i="0", configure="true",
                                              hostname=NAME, billingcycle="monthly", token=TOKEN, checkout="true"))
            gate.configured = gate.approved = True
            for extra in ("&paymentmethod=card", "&token=again", "&accepttos=on", "&renew=1"):
                gate.permit(w._CHECKOUT, form)
                request = dict(method="POST", url=gate.origin + w._CHECKOUT, postData=urlencode(form) + extra)
                with self.assertRaises(b._Stop):
                    gate.fetch(request, "Document", 1)
                with self.assertRaises(b._Stop):
                    gate.fetch(dict(request, postData=urlencode(form)), "Document", 1)
            gate.committed = True
            with self.assertRaises(b._Stop):
                gate.permit(w._CHECKOUT, form)
            conn.assert_not_called()


@unittest.skipUnless(os.geteuid() and b._binary(), "requires non-root headless Chrome")
class TestOrder(unittest.TestCase):
    def exercise(self, provider, scenario="", *, fixture=_Transport, offer=None, recover=None):
        net = self.net = fixture(provider, scenario)
        with tempfile.TemporaryDirectory() as home:
            with b._locked(home, provider, "home") as profile:
                gate = b._Gate(profile, "session_check", provider)
                gate.cookies.set_cookie(b._transfer_cookie(["mock", "fixture", None], provider))
                gate._save()
                gate.mark_verified("home")
            memory = {"ram_mb": "2000"} if provider == "adminvps" else {}
            def select(items):
                self.assertEqual(items, [dict(id="470", label=LABEL, price=net.price, currency=net.currency, term="month", **memory)])
                return "470"

            def approve(order):
                expected = dict(label=LABEL, price=net.price, currency=net.currency, term="month",
                                os="Ubuntu 24.04", name=NAME, **memory)
                expected.update(offer or {})
                self.assertEqual(order, expected)
                self.assertEqual(net.charges, 0)
                if scenario == "deny":
                    raise b._Stop("denied")
                net.approved = True
                return True

            def observe(step, event=None):
                if event and "pipe" in event:
                    self.assertIn(step, ("catalog", "configure", "cart", "order"))
                    self.assertFalse(net.charges)
                    if not scenario:
                        self.assertTrue(b._picture(event["pipe"].screen()))
                    net.views.append(step)
                elif event:
                    self.assertFalse(set(event) - {"boxes", "focus", "roles", "order_id"})

            with patch.object(w.pwd, "getpwuid", return_value=SimpleNamespace(pw_dir=home)), \
                    patch.object(b, "_connect", return_value=net), \
                    patch.object(w, "_pause", side_effect=AssertionError("unexpected polling")):
                recovery = recover
                if scenario.startswith("native_recover") and recovery is None:
                    recovery = dict(order_id="" if scenario.startswith("native_recover_bill") else "111",
                                    quote=dict(label=LABEL, price=net.price, currency=net.currency,
                                                               term="month", os="Ubuntu 24.04", name=NAME, **({} if scenario == "native_recover_low" else memory)))
                outcome = w.run(provider, "home", NAME, select, approve, observe, resume=scenario.startswith("native_resume"),
                                provision=recovery)
            for file in Path(home).rglob("*"):
                if file.is_file():
                    self.assertNotIn(outcome["password"].encode(), file.read_bytes())
            return outcome

    def test_two_public_catalog_layouts_real_chromium_orders_with_fixture_only(self):
        for provider in ("adminvps", "cloudvps"):
            with self.subTest(provider=provider):
                result = self.exercise(provider)
                self.assertEqual(result["order_id"], "111")
                self.assertEqual(result["host"], "1.1.1.1")
                self.assertEqual(self.net.charges, 1)
                self.assertEqual(result["password"], self.net.generated or "synthetic-only")
                self.assertEqual(set(self.net.views), {"catalog", "configure", "cart", "order"})
                self.assertFalse(any("id=80" in p for _, p in self.net.paths))

    def test_incompatible_adminvps_plans_cannot_reach_cart(self):
        for scenario in ("native_ram_low", "native_ram_missing", "native_ram_double"):
            with self.assertRaisesRegex(b._Stop, "no_compatible_plan"):
                self.exercise("adminvps", scenario)
            self.assertEqual(self.net.paths, [("GET", w._ROOT)])
        self.exercise("adminvps", "native_ram_mix")
        self.assertFalse(any("pid=471" in path for _, path in self.net.paths))
        with self.assertRaisesRegex(b._Stop, "node_memory"):
            self.exercise("adminvps", "native_recover_low")
        self.assertEqual(self.net.paths, [("GET", w._SERVICES), ("GET", w._ROOT)])

    def test_paid_recovery_only_reads_verified_service(self):
        outcome = self.exercise("adminvps", "native_recover")
        self.assertEqual(outcome["order_id"], "111")
        self.assertEqual(outcome["host"], "1.1.1.1")
        self.assertEqual(outcome["password"], "synthetic-only")
        expected = [("GET", w._SERVICES), ("GET", "/clientarea.php?action=productdetails&id=99")]
        self.assertEqual(self.net.paths, expected)
        self.assertEqual(self.net.views, [])
        for scenario in ("native_recover_mismatch", "native_recover_wrong"):
            with self.assertRaisesRegex(b._Stop, "unverified"):
                self.exercise("adminvps", scenario)
            self.assertEqual(self.net.paths, expected)

    def test_recover_only_with_paid_invoice_for_exact_host_and_price(self):
        result = self.exercise("adminvps", "native_recover_bill")
        self.assertEqual(result["order_id"], "invoice-777")
        self.assertEqual(self.net.charges, 0)
        self.assertEqual(self.net.paths, [("GET", w._SERVICES), ("GET", w._INVOICES),
                                         ("GET", "/viewinvoice.php?id=777"),
                                         ("GET", "/clientarea.php?action=productdetails&id=99")])
        for suffix in ("unpaid", "badname", "badprice"):
            with self.assertRaisesRegex(b._Stop, "unverified"):
                self.exercise("adminvps", "native_recover_bill_" + suffix)
            self.assertEqual(self.net.paths[-1], ("GET", "/viewinvoice.php?id=777"))
            self.assertEqual(self.net.charges, 0)

    def test_promo_included_backup_and_optional_extras(self):
        result = self.exercise("adminvps", "native_promo")
        self.assertEqual(result["order_id"], "111")
        self.assertEqual(self.net.charges, 1)
        for scenario in ("native_promo_paid", "native_promo_extra"):
            with self.assertRaisesRegex(b._Stop, "layout_changed"):
                self.exercise("adminvps", scenario)
            self.assertFalse(any(verb == "POST" for verb, _ in self.net.paths))

    def test_resume_own_unpaid_draft_does_not_add_another_item(self):
        self.assertEqual(self.exercise("adminvps", "native_resume")["order_id"], "111")
        self.assertFalse(any("a=add" in path for _, path in self.net.paths))
        self.assertEqual(self.net.charges, 1)
        for scenario in ("native_resume_wrong", "native_resume_partial", "native_resume_owner", "native_resume_stored"):
            with self.assertRaises(b._Stop):
                self.exercise("adminvps", scenario)
            self.assertEqual(self.net.charges, 0)
            self.assertFalse(any("a=add" in path for _, path in self.net.paths))

    def test_adminvps_native_table_and_untitled_form(self):
        result = self.exercise("adminvps", "native")
        self.assertEqual(result["order_id"], "111")
        self.assertEqual(self.net.charges, 1)
        for scenario in ("native_links", "native_price"):
            with self.assertRaisesRegex(b._Stop, "layout_changed"):
                self.exercise("adminvps", scenario)
            self.assertEqual(self.net.charges, 0)
            self.assertNotIn(("POST", "/cart.php"), self.net.paths)

    def test_coupon_is_attempted_once_and_discounts_the_first_month_only(self):
        for provider, cost, monthly in (("adminvps", "139.60", "349.00"), ("cloudvps", "7.60", "18.99")):
            with self.subTest(provider=provider):
                result = self.exercise(provider, "offer" if provider == "adminvps" else "redirect",
                                       fixture=_CouponTransport, offer=dict(promo="applied", price=cost, renewal=monthly))
                self.assertEqual(result["order_id"], "111")
                self.assertEqual((self.net.uses, self.net.charges), (1, 1))
                self.assertLess(self.net.paths.index(("POST", w._CART)), self.net.paths.index(("GET", w._CHECKOUT + "&e=false")))
                self.assertFalse(any("removepromo" in path for _, path in self.net.paths))

    def test_explicit_rejection_uses_new_full_price_approval(self):
        self.exercise("adminvps", "rejected", fixture=_CouponTransport, offer={"promo": "rejected"})
        self.assertEqual((self.net.uses, self.net.charges), (1, 1))

    def test_ambiguous_or_changed_discount_cannot_charge(self):
        for scenario in ("existing", "wrong_total", "wrong_currency", "wrong_discount", "full_checkout",
                         "other_code", "echo", "ambiguous", "foreign_item", "malicious_form",
                         "removed", "changed_renewal", "hidden_checkout", "invisible_discount",
                         "recurring_discount", "wrong_percent", "hidden_subtotal"):
            with self.subTest(scenario=scenario):
                with self.assertRaisesRegex(b._Stop, "layout_changed|quote_changed"):
                    self.exercise("adminvps", scenario, fixture=_CouponTransport,
                                  offer=dict(promo="applied", price="139.60", renewal="349.00"))
                self.assertEqual(self.net.uses, 0 if scenario in ("existing", "malicious_form") else 1)
                self.assertEqual(self.net.charges, 0)
                self.assertEqual(self.net.approved, scenario in ("removed", "changed_renewal"))

    def test_recover_cloud_only_matches_prior_ip_and_monthly_price(self):
        quote = dict(name=NAME, term="month", os="Ubuntu 24.04", label=LABEL, price="7.60",
                     renewal="18.99", currency="BYN", promo="applied")
        provision = dict(order_id="111", quote=quote, host="1.1.1.1")
        result = self.exercise("cloudvps", "recover_cloud", fixture=_CouponTransport, recover=provision)
        self.assertEqual((result["order_id"], result["host"]), ("111", "1.1.1.1"))
        self.assertEqual(self.net.paths, [("GET", w._SERVICES), ("GET", "/clientarea.php?action=productdetails&id=99")])
        self.assertFalse(self.net.views)
        for bad in (dict(provision, host="8.8.8.8"), dict(provision, order_id=""),
                    dict(provision, quote=dict(quote, renewal="21.99")),
                    dict(provision, quote=dict(quote, currency="USD")),
                    dict(provision, quote=dict(quote, term="year"))):
            with self.assertRaises(b._Stop):
                self.exercise("cloudvps", "recover_cloud", fixture=_CouponTransport, recover=bad)
            self.assertTrue(all(method == "GET" for method, _ in self.net.paths))
            self.assertEqual((self.net.charges, self.net.uses), (0, 0))

    def test_no_coupon_resubmission_on_resume(self):
        for case, offer in (("native_resume_offer", dict(promo="applied", price="139.60", renewal="349.00")),
                            ("native_resume_unavailable", dict(promo="unavailable"))):
            with self.subTest(case=case):
                self.exercise("adminvps", case, fixture=_CouponTransport, offer=offer)
                self.assertEqual((self.net.uses, self.net.charges), (0, 1))
                self.assertFalse(any("a=add" in path for _, path in self.net.paths))

    def test_paid_invoice_checks_discounted_total_but_service_shows_monthly(self):
        quote = dict(name=NAME, term="month", os="Ubuntu 24.04", label=LABEL, price="139.60",
                     renewal="349.00", currency="RUB", promo="applied", ram_mb="2000")
        provision = dict(order_id="", quote=quote)
        result = self.exercise("adminvps", "native_recover_bill_offer", fixture=_CouponTransport, recover=provision)
        self.assertEqual(result["order_id"], "invoice-777")
        self.assertTrue(all(method == "GET" for method, _ in self.net.paths))
        self.assertEqual((self.net.uses, self.net.charges), (0, 0))
        with self.assertRaisesRegex(b._Stop, "unverified"):
            self.exercise("adminvps", "native_recover_bill", fixture=_CouponTransport, recover=provision)

    def test_fail_closed_before_purchase_and_never_retry_unknown_outcome(self):
        for cause, expected, charges in (("occupied", "cart_not_empty", 0), ("extra", "layout_changed", 0),
                                         ("annual", "layout_changed", 0), ("renew", "quote_changed", 0),
                                         ("partial", "payment_required", 0), ("zero", "payment_required", 0), ("deny", "denied", 0),
                                         ("mutate", "quote_changed", 0), ("price", "quote_changed", 0),
                                         ("timeout", "unverified", 1), ("old", "unverified", 1)):
            with self.subTest(cause=cause):
                with self.assertRaisesRegex(b._Stop, expected):
                    self.exercise("adminvps", cause)
                self.assertEqual(self.net.charges, charges)
                self.assertFalse(any("id=80" in p for _, p in self.net.paths))
