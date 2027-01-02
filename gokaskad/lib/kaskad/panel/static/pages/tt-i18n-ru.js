/* Kaskad 3.3.7.17 — тексты части «TrustTunnel» (pages/tt.js), русский. Английские — tt-i18n-en.js. Ключи — «tt.*»
   (доска Claude Design «Kaskad TrustTunnel и IPv6 r2», HANDOFF «Новые ключи»); K.loadPart вливает их в общий словарь
   без перезаписи ключей ядра. tt.udpOnT, tt.udpMixedT, tt.ping, tt.self — копии слов сервера gw_in_tt.udp_on,
   udp_mixed, ping, self_note (тест сверяет с каталогом). */
window.KASKAD_I18N_ADD = window.KASKAD_I18N_ADD || {};
window.KASKAD_I18N_ADD["tt"] = {
  "tt.h3": "HTTP/3",
  "tt.on": "включён",
  "tt.off": "выключен",
  "tt.h3D": "вторая ссылка по UDP, тот же порт",
  "tt.linkTcp": "основная · TCP",
  "tt.linkUdp": "вторая · UDP",
  "tt.cert": "Сертификат",
  "tt.certLe": "домен {domain} · Let’s Encrypt до {date}",
  "tt.certDom": "домен {domain}",
  "tt.leUntil": "Let’s Encrypt до {date}",
  "tt.certSelf": "самоподписанный до {date}",
  "tt.certSelfNo": "самоподписанный",
  "tt.certRo": "Сертификат домена — меняется в «Домен и сайт».",
  "tt.on443": "На 443",
  "tt.on443Off": "выключен — нужен",
  "tt.sniName": "«Общий порт 443»",
  "tt.sniNode": "разбор по имени",
  "tt.on443Sw": "TrustTunnel на 443",
  "tt.on443D": "по TCP, по имени {host}",
  "tt.on443Dn": "по TCP, по имени в домене",
  "tt.on443Na": "Недоступно: «Общий порт 443» выключен.",
  "tt.on443Go": "Включить в «Домен и сайт»",
  "tt.udp": "UDP",
  "tt.udpOn": "общим путём устройств TrustTunnel",
  "tt.udpMixed": "закрыт — у устройств разные пути",
  "tt.udpNone": "нет устройств",
  "tt.portOne": "Один номер — сразу для TCP и UDP; UDP нужен только для HTTP/3.",
  "tt.udpOnT": "UDP (звонки, QUIC) через TrustTunnel: да — общим путём устройств TrustTunnel, без правил «Россия напрямую» и списков пользователя.",
  "tt.udpMixedT": "UDP (звонки, QUIC) через TrustTunnel закрыт: у устройств TrustTunnel разные пути. UDP работает, когда у всех устройств TrustTunnel один путь.",
  "tt.ping": "ping через TrustTunnel не работает — это нормально; проверяйте подключение открытием сайта.",
  "tt.self": "Без домена — самоподписанный сертификат: он в самой ссылке, и приложение проверяет именно его. Надёжнее — домен."
};
