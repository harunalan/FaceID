"""Luxriot EVO bağlantısı: digest kimlik doğrulamalı istek açıcı ve arşiv parçaları.

Kullananlar: okuyucu.py ve canli.py (canlı yayın izni: /live/<kamera>/addStreamToken), oynat.py (Kayıt izle:
/archive/<kamera>/stream ve /nextFrameTime). Giriş bilgileri ayarlar.py'den
(arayüzden kaydedildiyse şifreli kayıt, yoksa .env: LUXRIOT_URL, LUXRIOT_USER, LUXRIOT_PASS).
"""
import base64
import http.client
import json
import os
import re
import secrets
import time
import urllib.error
import urllib.request
from pathlib import Path

import ayarlar


def ana_no():
    """Ana kameranın Luxriot numarası; Luxriot kullanılmıyorsa boş."""
    return ayarlar.al("LUXRIOT_KAMERA")


# Kamera başka bir Luxriot sunucusundaysa görüntüsü oradan, aynı kullanıcıyla alınır; Luxriot'un kendi web sayfası da
# böyle yapar. {kamera no: "http://ip:port"}; yalnız ana sunucunun verdiği listeden yazılır (kameralar()), arayüzden adres alınmaz.
SUNUCULAR = Path(__file__).resolve().parent / "data" / "luxriot_sunucular.json"


def _sunucular():
    try:
        return json.loads(SUNUCULAR.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}


def _sunucular_yaz(liste):
    """liste: {no: adres | None}. None: ana sunucuda. Listede olmayan kameranın kaydı korunur."""
    eski = _sunucular()
    yeni = {no: u for no, u in {**eski, **liste}.items() if u}
    if yeni != eski:
        gecici = SUNUCULAR.with_name(f"{SUNUCULAR.name}.{secrets.token_hex(4)}.tmp")
        gecici.parent.mkdir(parents=True, exist_ok=True)
        gecici.write_text(json.dumps(yeni, indent=1), encoding="utf-8")
        os.replace(gecici, SUNUCULAR)


def sunuculari_unut():
    """Luxriot sunucusu değişti / silindi: hangi kameranın hangi sunucuda olduğu yeniden öğrenilir."""
    SUNUCULAR.unlink(missing_ok=True)


def env_oku():
    return ayarlar.env()


class _TekDeneme(urllib.request.HTTPDigestAuthHandler):
    """Şifre yanlışsa tek redde durur (hazır sınıf 6 kez dener; hesap kilitlenebilir)."""
    def __init__(self, pm):
        super().__init__(pm)
        self.retried = 5


def dene(kamera, baglanti=None):
    """Luxriot bilgileri doğru mu? Döner: o kameranın kaydı var mı (kamera boşsa yalnız giriş denenir). Hata iletisi kullanıcıya gösterilir."""
    a = Arsiv(baglanti, kamera)
    try:
        yol = f"/archive/{int(kamera)}/nextFrameTime?time={int((time.time() - 60) * 1000)}" if kamera else "/getExplicitEvoToken"
        urllib.request.build_opener(_TekDeneme(a._pm)).open(a.url + yol, timeout=8).read(100)
        return True
    except urllib.error.HTTPError as e:
        if e.code in (401, 403):
            raise ValueError("Luxriot kullanıcı adını ya da şifreyi kabul etmedi (tek deneme yapıldı).") from None
        if e.code == 500:                         # giriş kabul edildi, bu kameranın kaydı yok
            return False
        raise ValueError(f"Bu adres Luxriot gibi yanıt vermedi (yanıt {e.code}). Adresi ve portu kontrol edin.") from None
    except (OSError, ValueError, http.client.HTTPException):
        raise ValueError(f"Luxriot'a ulaşılamadı ({a.url}). Adresi ve portu kontrol edin.") from None


class Arsiv:
    def __init__(self, baglanti=None, kamera=None):
        """baglanti: (adres, kullanıcı, şifre); verilmezse kayıtlı ayar. kamera: hangi kamera için (başka sunucuda olabilir)."""
        env = dict(zip(("LUXRIOT_URL", "LUXRIOT_USER", "LUXRIOT_PASS"), baglanti)) if baglanti else env_oku()
        if not env.get("LUXRIOT_USER") or not env.get("LUXRIOT_PASS"):
            raise ValueError("Luxriot bağlantısı kayıtlı değil (Cihazlar > Luxriot sunucusu).")
        self.url = (None if baglanti or not kamera else _sunucular().get(str(kamera))) or env["LUXRIOT_URL"].rstrip("/")
        pm = urllib.request.HTTPPasswordMgrWithDefaultRealm()
        pm.add_password(None, self.url, env["LUXRIOT_USER"], env["LUXRIOT_PASS"])
        self._pm = pm

    def _acici(self):   # iş parçacığı başına ayrı (digest sayaçları karışmasın)
        return urllib.request.build_opener(urllib.request.HTTPDigestAuthHandler(self._pm))

    def parca(self, acici, utcms, kamera=None):
        """utcms anından başlayan bir video parçası. Döner: (bayt, başlangıç_ms, bitiş_ms) ya da None."""
        for deneme in range(4):
            try:
                r = acici.open(f"{self.url}/archive/{int(kamera or ana_no())}/stream?time={utcms}&streamType=mainStream", timeout=120)
                govde = r.read()
                return govde, int(r.headers["X-Stream-Start-Time"]), int(r.headers["X-Stream-End-Time"])
            except urllib.error.HTTPError as e:
                if e.code == 500:          # o anda kayıt yok
                    return None
                time.sleep(2 * (deneme + 1))
            except (urllib.error.URLError, TimeoutError, ConnectionError, KeyError):
                time.sleep(2 * (deneme + 1))
        raise RuntimeError(f"Parça alınamadı: {utcms}")

    def sonraki_kare(self, acici, utcms, kamera=None):
        try:
            r = acici.open(f"{self.url}/archive/{int(kamera or ana_no())}/nextFrameTime?time={utcms}", timeout=30)
            return int(r.read().decode().strip().strip('"'))
        except (urllib.error.HTTPError, ValueError):
            return None


# ---- Luxriot'taki kameraların listesi: sunucunun kendi web sayfasının kullandığı yol (yalnız okuma).
def _der(b, i):
    n = b[i + 1]
    i += 2
    if n & 128:
        k = n & 127
        n, i = int.from_bytes(b[i:i + k], "big"), i + k
    return b[i:i + n], i + n


def _acik_anahtar(pem):
    b = base64.b64decode(re.sub(r"-----[^-]+-----|\s", "", pem))
    ic, _ = _der(b, 0)
    if ic[0] == 0x30:                             # SubjectPublicKeyInfo: içindeki RSAPublicKey
        _, i = _der(ic, 0)
        ic, _ = _der(_der(ic, i)[0][1:], 0)
    n, i = _der(ic, 0)
    return int.from_bytes(n, "big"), int.from_bytes(_der(ic, i)[0], "big")


def _rsa(metin, anahtar):
    n, e = anahtar
    boy, m = (n.bit_length() + 7) // 8, metin.encode()
    dolgu = bytes(secrets.randbelow(255) + 1 for _ in range(boy - 3 - len(m)))
    return base64.b64encode(pow(int.from_bytes(b"\0\2" + dolgu + b"\0" + m, "big"), e, n).to_bytes(boy, "big")).decode()


def kameralar():
    """Kayıtlı Luxriot kullanıcısının gördüğü kameralar: [{"no", "ad", "sunucu", "yok"}]. sunucu: kamera başka bir Luxriot
    sunucusundaysa adresi, yoksa None. yok: o sunucunun adresi bilinmiyor, seçilemez. Hata iletisi kullanıcıya gösterilir."""
    a = Arsiv()

    def ac(yol, **bas):
        return urllib.request.build_opener(_TekDeneme(a._pm)).open(urllib.request.Request(a.url + yol, headers=bas), timeout=8)
    try:
        with ac("/") as r:
            anahtar = _acik_anahtar(re.search(r'id="pub_key"[^>]*>([^<]+)<', r.read().decode("utf-8", "replace"))[1])
        with ac("/getExplicitEvoToken") as r:
            jeton = json.loads(r.read())["token"]
        ben = secrets.token_hex(5)

        def imza():
            return _rsa(f"{ben}---{jeton}---{secrets.token_hex(5)}", anahtar)
        ac("/createAuthToken", **{"Add-Token": imza()}).close()
        b, son = b"", time.monotonic() + 8
        with ac("/channels2?token=" + imza(), Accept="text/event-stream") as r:      # olay akışı: ilk "added" listenin tamamı
            while time.monotonic() < son and len(b) < 5_000_000 and not re.search(rb"\n\r?\n", b):
                p = r.read1(65536)
                if not p:
                    break
                b += p
        d = json.loads("".join(re.findall(r"(?m)^data: ?(.*?)\r?$", b.decode("utf-8", "replace"))))
        yer = {s["id"]: s.get("ip") for s in d.get("servers", [])}
        l = [{"no": str(int(c["id"])), "ad": str(c.get("title") or c["id"])[:80],
              "sunucu": None if c.get("server") == 101 else str(yer.get(c.get("server")) or "başka sunucu")} for c in d["channels"]]
        for c in l:
            c["yok"] = bool(c["sunucu"]) and not re.fullmatch(r"[A-Za-z0-9.-]{1,200}(:[0-9]{1,5})?", c["sunucu"])
        _sunucular_yaz({c["no"]: f"http://{c['sunucu']}" if c["sunucu"] else None for c in l if not c["yok"]})
        return sorted(l, key=lambda c: c["ad"])
    except urllib.error.HTTPError as e:
        if e.code in (401, 403):
            raise ValueError("Luxriot kullanıcı adını ya da şifreyi kabul etmedi (tek deneme yapıldı).") from None
        raise ValueError(f"Luxriot kamera listesini vermedi (yanıt {e.code}).") from None
    except (OSError, http.client.HTTPException):
        raise ValueError(f"Luxriot'a ulaşılamadı ({a.url}).") from None
    except (ValueError, KeyError, TypeError, IndexError, AttributeError):
        raise ValueError("Luxriot kamera listesi okunamadı.") from None
