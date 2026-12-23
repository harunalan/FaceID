"""Kapı açma komutu: ağdaki bir röleye / akıllı ev sistemine HTTP isteği.

Shelly, ESP8266/ESP32, Home Assistant webhook, kapı paneli gibi "şu adrese istek gelince röleyi kısa süre çek"
diyebilen her cihazla çalışır. Rölenin kendini kapatma süresi (ör. 1 sn) cihazın kendisinde ayarlanır.
İstek yeniden DENENMEZ (kapı iki kez açılmasın) ve yönlendirme izlenmez (başlıktaki anahtar başka yere gitmesin).
Yalnız kapi.py üzerinden, oradaki kilitlerden geçtikten sonra çağrılır.
"""
import base64
import re
import urllib.error
import urllib.request
from urllib.parse import unquote, urlsplit, urlunsplit

YONTEMLER = ("GET", "POST", "PUT")
ZAMAN_ASIMI_SN = 5


class _Yonlendirme(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


def dogrula(url, yontem="GET"):
    url, yontem = str(url or "").strip(), str(yontem or "GET").strip().upper()
    try:
        p = urlsplit(url)
        p.port                                     # geçersiz port burada hata verir
        gecerli = p.scheme in ("http", "https") and p.hostname and not re.search(r"\s", url) and len(url) <= 400
    except ValueError:
        gecerli = False
    if not gecerli:
        raise ValueError("Kapı adresi http:// ya da https:// ile başlamalı (örnek: http://192.168.1.50/relay/0?turn=on)")
    if yontem not in YONTEMLER:
        raise ValueError("Kapı isteği yöntemi GET, POST ya da PUT olmalı.")
    return url, yontem


def goster(url):
    """Ekranda görünen adres: kullanıcı adı, şifre ve sorgu kısmı gösterilmez."""
    p = urlsplit(url)
    return f"{p.scheme}://{p.netloc.rsplit('@', 1)[-1]}{p.path}"


def basliklar(metin):
    """'Authorization: Bearer abc | X-Anahtar: 1' -> sözlük"""
    d = {}
    for parca in str(metin or "").split("|"):
        if parca.strip():
            ad, iki, deger = parca.partition(":")
            if not iki or not re.fullmatch(r"[A-Za-z0-9-]+", ad.strip()):
                raise ValueError(".env: KAPI_HTTP_BASLIK 'Ad: değer' biçiminde olmalı (birden çoksa | ile ayırın)")
            d[ad.strip()] = deger.strip()
    return d


def ac(url, yontem="GET", baslik="", govde=""):
    """İsteği bir kez gönderir. 2xx dışındaki yanıt ya da bağlantı hatası istisna olur."""
    url, yontem = dogrula(url, yontem)
    b = basliklar(baslik)
    p = urlsplit(url)
    if p.username is not None:                     # http://ad:sifre@adres -> Basic kimlik doğrulama
        kimlik = f"{unquote(p.username)}:{unquote(p.password or '')}".encode()
        b.setdefault("Authorization", "Basic " + base64.b64encode(kimlik).decode())
        url = urlunsplit((p.scheme, p.netloc.rsplit("@", 1)[-1], p.path, p.query, ""))
    veri = govde.encode("utf-8") if govde else (b"" if yontem != "GET" else None)
    if govde:
        b.setdefault("Content-Type", "application/json" if govde.lstrip()[:1] in "{[" else "text/plain; charset=utf-8")
    try:
        with urllib.request.build_opener(_Yonlendirme).open(
                urllib.request.Request(url, data=veri, headers=b, method=yontem), timeout=ZAMAN_ASIMI_SN) as r:
            return {"yanit": f"HTTP {r.status}"}
    except urllib.error.HTTPError as e:
        raise ConnectionError(f"kapı cihazı HTTP {e.code} yanıtı verdi") from None
    except urllib.error.URLError as e:
        raise ConnectionError(f"kapı cihazına ulaşılamadı ({e.reason})") from None
