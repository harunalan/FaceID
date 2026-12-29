"""Kapı kuralları testi: geçici klasörde, sahte kapıyla. Kamera, model ve gerçek kapı gerekmez.
    python testler/test_kapi.py
"""
import json
import os
import shutil
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

KOD = Path(__file__).resolve().parent.parent
T = Path(tempfile.mkdtemp(prefix="faceid_test_"))
sys.path.insert(0, str(KOD))
os.chdir(T)
(T / "data/canli").mkdir(parents=True)
(T / "data/kapi").mkdir()

ISTEK, KOD_YANIT = [], [200]


class Role(BaseHTTPRequestHandler):
    def do_GET(self):
        ISTEK.append((time.monotonic(), self.path, self.headers.get("Authorization")))
        time.sleep(0.15)
        self.send_response(KOD_YANIT[0])
        if KOD_YANIT[0] == 302:
            self.send_header("Location", "/baska")
        self.end_headers()

    def log_message(self, *a):
        pass


sunucu = HTTPServer(("127.0.0.1", 0), Role)
threading.Thread(target=sunucu.serve_forever, daemon=True).start()
ADRES = f"127.0.0.1:{sunucu.server_port}"

import ayarlar  # noqa: E402
import kamera_sifre  # noqa: E402
ayarlar.ENV, kamera_sifre.DOSYA = T / ".env", T / "guvenlik" / "kamera_sifre.json"      # gerçek kayda dokunma
ayarlar._onbellek = dict(ayarlar.VARSAYILAN, KAMERA_KAYNAK="rtsp://ad:gizli@192.0.2.1/yayin", KAPI_SISTEMI="http",
                         KAPI_HTTP_URL=f"http://ad:gizli@{ADRES}/ac?turn=on")
import cihazlar  # noqa: E402
import kamera  # noqa: E402
import kapi  # noqa: E402
import kapi_http  # noqa: E402
import takvim  # noqa: E402
import yetki  # noqa: E402

HEP = [[["00:00", "24:00"]]] * 7
SONUC = []


def yaz(yol, d):
    (T / yol).write_text(d if isinstance(d, str) else json.dumps(d, ensure_ascii=False), encoding="utf-8")


def temiz(yetkili=("A", "B", "C", "D")):
    ISTEK.clear()
    KOD_YANIT[0] = 200
    yaz("data/yetki.json", {"kapilar": {"ana_kapi": {"herkes": False, "istisna": list(yetkili)}}})
    yaz("data/gruplar.json", {"gruplar": []})
    yaz("data/takvim.json", {"genel": HEP, "kisiler": {}})
    yaz("data/canli/ayar.json", {"sistem_acik": True})
    yaz("data/kapi/ayar.json", {"mod": "aktif", "bekleme_sn": 5.0, "min_guven": 90})
    takvim._onbellek, takvim._sorun_t = None, -1e9
    kapi._sira = kapi._Sira()


def tetik(isim, yas=0.0, kaynak="otomatik", guven=99):
    return kapi.tetikle(isim, 0.6, guven=guven if isim else None, kaynak=kaynak,
                        kare_t=time.time() - yas if kaynak == "otomatik" else None)["durum"]


def bak(ad, ok, ek=""):
    SONUC.append(bool(ok))
    print("GEÇTİ" if ok else "KALDI", ad, "" if ok else ek)


def hata_verir(f, *a):
    try:
        f(*a)
    except (ValueError, OSError):
        return True
    return False


temiz()
bak("yetkili kişiye bir istek gider", tetik("A") == "gonderildi" and len(ISTEK) == 1, ISTEK)
bak("adresteki ad/şifre başlıkla gönderilir", ISTEK[0][1] == "/ac?turn=on" and (ISTEK[0][2] or "").startswith("Basic "), ISTEK)
temiz()
bak("yetkisiz kişiye açılmaz", tetik("Yabancı") == "yetkisiz" and not ISTEK)
bak("tanınmayan kişiye açılmaz", tetik(None) == "reddedildi" and not ISTEK)
bak("zayıf tanımada açılmaz", tetik("A", guven=80) == "dusuk_guven" and not ISTEK)
bak("eski görüntüyle açılmaz", tetik("A", yas=9) == "eski_goruntu" and not ISTEK)
for ad, dosya, icerik in (("yetki", "data/yetki.json", '{"kap'), ("grup", "data/gruplar.json", "{"), ("takvim", "data/takvim.json", "{"),
                          ("ana anahtar", "data/canli/ayar.json", "{"), ("kapı modu", "data/kapi/ayar.json", "{")):
    temiz()
    yaz(dosya, icerik)
    d = tetik("A")
    bak(f"{ad} dosyası bozuksa açılmaz", not ISTEK, d)
temiz()
yaz("data/canli/ayar.json", {"sistem_acik": False})
bak("sistem kapalıyken elle de açılmaz", tetik(None, kaynak="elle") == "sistem_kapali" and not ISTEK)
temiz()
r = [None] * 5
L = [threading.Thread(target=lambda i=i, a=a: r.__setitem__(i, tetik(a))) for i, a in enumerate("ABCDA")]
[t.start() for t in L]
[t.join() for t in L]
bak("yan yana gelenlere tek komut", len(ISTEK) == 1 and sorted(r) == ["bekleme"] * 4 + ["gonderildi"], r)
bak("elle açma da aynı bekleme içinde", tetik(None, kaynak="elle") == "bekleme")
kapi._sira.son -= 5
bak("süre dolunca yeniden açılır", tetik("B") == "gonderildi" and len(ISTEK) == 2)
temiz()
KOD_YANIT[0] = 500
bak("röle hata verirse kaydedilir, yeniden denenmez", tetik("A") == "hata" and len(ISTEK) == 1 and tetik("B") == "bekleme")
temiz()
KOD_YANIT[0] = 302
bak("yönlendirme izlenmez", tetik("A") == "hata" and len(ISTEK) == 1, ISTEK)
temiz()
yaz("data/kapi/ayar.json", {"mod": "deneme"})
bak("deneme modunda istek gitmez", tetik("A") == "deneme" and not ISTEK)

temiz()
k = cihazlar.kapi_ekle({"ad": "Depo", "url": f"http://{ADRES}/depo"})
RTSP = {"ip": "192.0.2.2", "port": 554, "kullanici": "ad", "sifre": "gizli", "yol": "/yayin"}
kam = cihazlar.kamera_ekle({"ad": "Arka", "kaynak": "rtsp", "rtsp": RTSP, "kapi": k["id"]})
bak("ek kapı elle açılır", kapi.elle_ac(k["id"], True)["durum"] == "gonderildi" and ISTEK[-1][1] == "/depo")
bak("'sadece elle' kapı otomatik açılmaz", kapi.otomatik_ac(k["id"], kam["id"], "A", .6, guven=99)["durum"] == "reddedildi")
bak("aynı kamera ikinci kez eklenmez", hata_verir(cihazlar.kamera_ekle, {"ad": "X", "kaynak": "rtsp", "rtsp": RTSP}))
bak("arayüze giden listede şifre yok", "gizli" not in json.dumps(cihazlar.ozet()) and "turn=on" not in json.dumps(cihazlar.ozet()))
bak("kayıt dosyasında adres ve şifre açık yazmaz", not any(x in (T / "data/cihazlar.json").read_text(encoding="utf-8") for x in ("gizli", "192.0.2.2", ADRES)))
cihazlar.kapi_guncelle({"id": k["id"], "mod": "otomatik"})
kapi._ek_sira.clear()
yaz("data/yetki.json", {"kapilar": {k["id"]: {"herkes": False, "istisna": ["A"]}}})
n = len(ISTEK)
bak("otomatik ek kapı yetkisize açılmaz", kapi.otomatik_ac(k["id"], kam["id"], "B", .6, guven=99)["durum"] == "yetkisiz" and len(ISTEK) == n)
bak("otomatik ek kapı yetkiliye açılır", kapi.otomatik_ac(k["id"], kam["id"], "A", .6, guven=99)["durum"] == "gonderildi" and ISTEK[-1][1] == "/depo")
bak("ana kapı bağlı değilken istek gitmez", (setattr(kapi, "HAZIR", False), kapi._sira.__init__(), yaz("data/yetki.json", {"kapilar": {"ana_kapi": {"herkes": True, "istisna": []}}}),
    n := len(ISTEK), tetik("A") == "kapali" and len(ISTEK) == n)[-1])
kapi.HAZIR = True
bak("geçersiz kamera ve kapı adresleri reddedilir",
    all(hata_verir(kamera.tur, x) for x in ("", "7777", "file:///c:/x", "usb:x", "rtsp://", "rtsp://a b/c"))
    and all(hata_verir(kapi_http.dogrula, x) for x in ("", "ftp://x/y", "file:///x", "http://", "http://a:99999/x")))
bak("geçerli kamera adresleri", [kamera.tur(x) for x in ("rtsp://a:b@h:554/s?x=1", "usb:0", "luxriot:12", "http://h/v")] == ["ag", "usb", "luxriot", "ag"])

sunucu.shutdown()
os.chdir(KOD)
shutil.rmtree(T, ignore_errors=True)
print(f"\n{sum(SONUC)}/{len(SONUC)} geçti")
sys.exit(0 if all(SONUC) else 1)
