"""Yönetim ekranı. Varsayılan: sadece bu bilgisayar (127.0.0.1). Yönetici girişi zorunlu (guvenlik.py).
Ağa açmak için .env: FACEID_DINLE=0.0.0.0 + FACEID_ADRES + FACEID_TLS_SERTIFIKA/ANAHTAR (HTTPS zorunlu).
IIS altında: web.config (HttpPlatformHandler) bu dosyayı başlatır, portu HTTP_PLATFORM_PORT ile verir; alan adı ve
HTTPS IIS sitesindedir (IIS_KURULUM.md, iis_kurulum.ps1).

    python galeri.py        ->  http://127.0.0.1:8770/

- Kişiler: isim yazarak eklenir (fotoğraf gerekmez); yeniden adlandırılır, profil resmi seçilir, silinir.
- İşaretleme: her geçişin net yüzü tek tek gösterilir; kim olduğunu seçersin ya da "Kullanılmayacak".
- Kişi sayfası: o kişinin tüm geçişleri; başka kişiye taşı / kullanılmayacak yap / işareti kaldır (toplu).
- Kullanılmayacak işaretli geçişlerin yüz verisi tek tuşla kalıcı silinir (temizlik.py).
Görüntüsü çok kötü olan işaretsiz geçişler hiç gösterilmez (birlestir.GOSTER_*).
"""
import base64
import html as html_kacis
import json
import hmac
import os
import re
import secrets
import socket
import ssl
import sys
import time
from http.cookies import CookieError, SimpleCookie
from datetime import datetime
from functools import partial
import gzip
import ipaddress
import msvcrt
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse
from threading import Lock

os.chdir(os.path.dirname(os.path.abspath(__file__)))   # nereden başlatılırsa başlatılsın veri yolları doğru olsun
import arsiv  # noqa: E402
import ayarlar  # noqa: E402
import birlestir  # noqa: E402
import canli  # noqa: E402
import cihazlar  # noqa: E402
import kapi
import sablon
import takvim
import yetki
import oynat
import rtsp
import temizlik
import guvenlik
import zkteco

VERI = Path("data").resolve()
# ---- IIS: HttpPlatformHandler bu süreci başlatır ve portu HTTP_PLATFORM_PORT ile verir. Alan adı, HTTPS
# sertifikası ve dış dünya IIS'tedir; uygulama yalnız 127.0.0.1'de, IIS'in ilettiği düz HTTP'yi dinler.
_IIS_PORT = os.environ.get("HTTP_PLATFORM_PORT", "")
IIS = _IIS_PORT.isdigit()
PORT = int(_IIS_PORT) if IIS else ayarlar.tamsayi("FACEID_PORT")
# ---- erişim ve güvenlik: yönetici girişi zorunlu; ağa açmak için HTTPS zorunlu (guvenlik.py)
DINLE = "127.0.0.1" if IIS else (ayarlar.al("FACEID_DINLE") or "127.0.0.1")
TLS_SERTIFIKA, TLS_ANAHTAR = ("", "") if IIS else (ayarlar.al("FACEID_TLS_SERTIFIKA"), ayarlar.al("FACEID_TLS_ANAHTAR"))
TLS = bool(TLS_SERTIFIKA or TLS_ANAHTAR)
SEMA = "https" if TLS else "http"
ADRESLER = [a.strip().lower() for a in ayarlar.al("FACEID_ADRES").split(",") if a.strip()]
if IIS:                                      # web.config'te yazan alan adı da geçerli (.env olmadan da çalışsın)
    ADRESLER += [a for a in (x.strip().lower() for x in os.environ.get("FACEID_ADRES", "").split(",")) if a and a not in ADRESLER]
if IIS:
    # IIS sitesinin alan adı (iis_kurulum.ps1 site bağlamasından .env FACEID_ADRES'e yazar); port yazılmamışsa 80/443
    _YEREL = {f"127.0.0.1:{PORT}", f"localhost:{PORT}"}
    _IZINLI_HOST = _YEREL | set(ADRESLER) | {f"{a}:{p}" for a in ADRESLER if ":" not in a for p in (80, 443)}
    _IZINLI_ORIGIN = {f"{s}://{a}" for s in ("http", "https") for a in ADRESLER} | {f"http://{h}" for h in _YEREL}
else:
    _IZINLI_HOST = {f"127.0.0.1:{PORT}"} | {f"{a}:{PORT}" for a in ADRESLER}       # DNS rebinding'e karşı: başka Host reddedilir
    _IZINLI_ORIGIN = {f"{SEMA}://{h}" for h in _IZINLI_HOST}
_GIRIS_CSRF = secrets.token_urlsafe(32)      # giriş formu için (oturum açılınca oturuma özel belirteç kullanılır)
CEREZ = "__Host-faceid" if TLS else "faceid_oturum"
GIRIS_SAYFA = Path(__file__).with_name("giris.html")
# Dışarıya sunulan dosyalar SADECE bunlar (yüz/geçiş resimleri, kayıt kareleri). data/ altındaki diğer her şey
# (yetki.json, kisiler.json, log, eski ...) sunulmaz; klasör listesi de kapalı.
_DOSYA_DESEN = re.compile(r"/(?:tani/[0-9A-Za-z_\-./]+\.(?:jpg|jpeg|png|webp)|canli/yuz/[0-9A-Za-z_\-]+\.jpg"
                          r"|canli/klip/[0-9A-Za-z_\-]+/(?:\d{3}\.jpg|meta\.json))")


def _ip_temizle(deger):
    """IIS'in ilettiği istemci adresi: '1.2.3.4', '1.2.3.4:5678', '[::1]:5678' ya da '::1' -> IP; geçersizse None."""
    d = deger.strip()
    if d.startswith("[") and "]" in d:
        d = d[1:d.index("]")]
    elif d.count(":") == 1:
        d = d.split(":")[0]
    try:
        return str(ipaddress.ip_address(d))
    except ValueError:
        return None


def ag_ayarlarini_dogrula():
    """Güvensiz ağ ayarıyla sunucu hiç başlamaz."""
    if IIS:
        if not ADRESLER:
            print("UYARI: alan adı boş; web.config'te FACEID_ADRES yazılmalı (KURULUM.cmd bunu sitenin Host name alanından alır).", flush=True)
        return
    if DINLE not in ("127.0.0.1", "0.0.0.0"):
        raise ValueError(".env: FACEID_DINLE 127.0.0.1 (sadece bu bilgisayar) ya da 0.0.0.0 (ağa açık) olmalı")
    if TLS and not (Path(TLS_SERTIFIKA).is_file() and Path(TLS_ANAHTAR).is_file()):
        raise ValueError(".env: FACEID_TLS_SERTIFIKA ve FACEID_TLS_ANAHTAR dosyaları bulunamadı")
    if DINLE != "127.0.0.1":
        if not TLS:
            raise ValueError("Arayüz ağa açılacaksa HTTPS zorunlu: .env'de FACEID_TLS_SERTIFIKA ve FACEID_TLS_ANAHTAR verin")
        if not ADRESLER:
            raise ValueError("Arayüz ağa açılacaksa .env'de FACEID_ADRES (tarayıcıya yazılacak sunucu adı ya da IP) gerekli")
_kilit = Lock()
YOK = birlestir.KULLANILMAYACAK
CANLI = canli.Canli()       # ana kamera (sunucu başlayınca çalışır; otomatik kapı tetiği SADECE bunda)
EK = {}                     # ek kameralar: id -> canli.Canli (Cihazlar sayfasından eklenir; kapı tetiği yok)
_kamera_kilit = Lock()


def kameralari_esitle():
    """Cihazlar kaydına göre ek kamera örneklerini başlatır / durdurur / günceller."""
    with _kamera_kilit:
        kayit = {k["id"]: k for k in cihazlar.oku()["kameralar"] if k.get("etkin")}
        for kid in list(EK):
            k = kayit.get(kid)
            c = EK[kid]
            if k is None or (k["luxriot"], k["taraf"], k.get("rtsp"), k.get("kaynak") or "luxriot") != (c.luxriot, c.taraf, c.rtsp, c.kaynak):
                c.durdur()
                del EK[kid]
            else:                                   # canlı güncellenebilenler
                c.ad = k["ad"]
                c.cizgi_uygula(k.get("cizgi") or c.cizgi, k.get("yon"))
                c.calisma = cihazlar.calisma(k)
                c.kapi_esitle(k.get("kapi"))         # bağlı kapı / kapının otomatik olup olmadığı
        for kid, k in kayit.items():
            if kid not in EK:
                EK[kid] = canli.Canli(k)
                EK[kid].baslat()
        ana = cihazlar.ana_kamera()
        CANLI.ad, CANLI.calisma = ana["ad"], ana["calisma"]
        CANLI.kapi_esitle()


def kamera_sec(kid):
    if kid in (None, "", cihazlar.ANA):
        return CANLI
    c = EK.get(kid)
    if c is None:
        raise ValueError("Kamera bulunamadı ya da kapalı.")
    return c


# ---------------------------------------------------------------- kullanıcı yetkileri
# Yönetici: hepsi. Standart kullanıcı: SADECE aşağıdaki adresler, onlar da yalnız atanan kamera / kapı için. Listede olmayan her
# adres (sonradan eklenecekler dahil) standart kullanıcıya kapalıdır. Arayüzde düğme gizlemek yetki sayılmaz; karar buradadır.
STANDART_GET = {"/", "/etiket", "/api/hesap", "/api/sistem", "/api/izleme", "/api/canli", "/canli/kare.jpg", "/canli/akis.mjpg"}
STANDART_POST = {"/api/kapi/ac", "/api/kapi/elle"}
KAPI_YOLLARI = ("/api/kapi/ac", "/api/kapi/elle")
KAMERA_YOLLARI = ("/api/canli", "/canli/kare.jpg", "/canli/akis.mjpg")
DEGISMELI_GET = {"/", "/etiket", "/api/hesap", "/api/sistem"}          # başkasının verdiği şifreyle yalnız şifre değiştirilir
_GECIS_DOSYA = re.compile(r"/(canli/yuz/[0-9A-Za-z_\-]+\.jpg|canli/klip/[0-9A-Za-z_\-]+)(?:/(?:\d{3}\.jpg|meta\.json))?")


def yonetici_mi(o):
    return o.get("rol") == "yonetici"


def kamera_izinli(o, kid):
    return yonetici_mi(o) or (kid or cihazlar.ANA) in o["kameralar"]


def kapi_izinli(o, kid):
    return yonetici_mi(o) or (kid or cihazlar.ANA_KAPI) in o["kapilar"]


def dosya_izinli(o, dosya):
    """Standart kullanıcı yalnız atanan kameranın geçiş resmini / kaydını açabilir; arşiv (/tani) yöneticiye özeldir."""
    if yonetici_mi(o):
        return True
    m = _GECIS_DOSYA.fullmatch(dosya)
    kam = CANLI.olay_kamerasi(m[1]) if m else None
    return kam is not None and kam in o["kameralar"]


def _istenen_kapi(yol, v):
    return cihazlar.ANA_KAPI if yol == "/api/kapi/ac" else (v.get("kapi") or cihazlar.ANA_KAPI)


def _kapi_adi(kid):
    k = cihazlar.ana_kapi() if kid == cihazlar.ANA_KAPI else cihazlar.kapi_bul(kid)
    return k["ad"] if k else str(kid)[:40]


def _kapi_durumu(k):
    """Arayüzdeki kapı kartı: elle şu an açılabilir mi, açılamıyorsa neden."""
    sabit = k["id"] == cihazlar.ANA_KAPI
    mod = kapi.ayar()["mod"]
    neden = ("FaceID kapalı" if not kapi.sistem_acik() else "kapı bağlı değil" if sabit and not kapi.HAZIR else "kapı tetiği kapalı" if sabit and mod == "kapali"
             else "kapı kapatılmış" if not sabit and not k.get("etkin") else None)
    return {"id": k["id"], "ad": k["ad"], "acilir": neden is None, "neden": neden, "deneme": sabit and mod == "deneme",
            "otomatik": sabit or k.get("mod") == "otomatik"}


def _kapi_kayitlari(o, kapilar=None, n=12):
    """Son kapı olayları; standart kullanıcıya yalnız atanan kapılar, kişi/skor ayrıntısı olmadan."""
    sonuc = []
    for r in kapi.son_kayitlar(300):
        kid = r.get("kapi_id") or (cihazlar.ANA_KAPI if r.get("kapi") == kapi.KAPI else None)
        if kid is None or not kapi_izinli(o, kid) or (kapilar is not None and kid not in kapilar):
            continue
        sonuc.append(r if yonetici_mi(o) else {a: r.get(a) for a in ("zaman", "kapi", "isim", "kaynak", "durum")})
        if len(sonuc) == n:
            break
    return sonuc


def _olay_gorunen(o, olay):
    """Standart kullanıcıya geçişin yalnız gereken alanları (benzerlik skoru, en yakın kişi tahmini ve işaretler gitmez)."""
    if yonetici_mi(o):
        return olay
    d = {a: olay.get(a) for a in ("id", "t", "tarih", "saat", "yon", "isim", "yuz_sayisi", "resim", "klip", "kamera", "guven", "seviye")}
    if olay.get("kontrol") == "yanlis":              # yönetici düzeltmişse doğru kişi görünür
        d["isim"] = olay.get("gercek")
    kam = next((c for c in [CANLI, *EK.values()] if c.kid == olay.get("kamera")), None)
    if olay.get("tetik") and kam and kam.bagli_kapi and kapi_izinli(o, kam.bagli_kapi):
        d["tetik"] = {"durum": olay["tetik"].get("durum")}
    return d


def _bagli_kapi(c):
    if c.ana:
        return cihazlar.ana_kapi()
    return cihazlar.kapi_bul(c.bagli_kapi) if c.bagli_kapi else None


def canli_ozet(o, c):
    """Tek kamera sayfası: yalnız o kameranın geçişleri, sayaçları ve bağlı kapısı."""
    d = c.ozet(tek=True)
    k = _bagli_kapi(c)
    k = k if k and kapi_izinli(o, k["id"]) else None
    d["bagli"] = _kapi_durumu(k) if k else None
    kayitlar = _kapi_kayitlari(o, {k["id"]}) if k else []
    if yonetici_mi(o):
        d["kapi"]["kayitlar"] = kayitlar
        return d
    return {"tek": True, "durum": {a: d["durum"].get(a) for a in ("baglanti", "fps", "gecikme", "kisi", "mod")},
            "calisma": d["calisma"], "sonraki_acilis": d["sonraki_acilis"], "sayac": d["sayac"], "bagli": d["bagli"],
            "kamera": {"id": c.kid, "ad": c.ad, "ana": c.ana, "calisma": c.calisma, "boyut": list(c.boyut)},
            "kameralar": [{a: x[a] for a in ("id", "ad", "ana", "baglanti")} for x in d["kameralar"] if x["id"] in o["kameralar"]],
            "kapi": {"ad": k["ad"] if k else "", "seviye": d["kapi"]["seviye"], "ek": [], "kayitlar": kayitlar},
            "olaylar": [_olay_gorunen(o, x) for x in d["olaylar"]]}


def izleme_ozet(o):
    """Çoklu görünüm: izin verilen tüm kameralar (küçük kare /canli/kare.jpg ile) ve kapılar, tek istekte."""
    kayit = cihazlar.oku()
    bugun = datetime.now().strftime("%Y-%m-%d")
    say = {}
    with CANLI.kilit:
        for x in reversed(CANLI.olaylar):
            kid = x.get("kamera") or cihazlar.ANA
            if x.get("tarih") != bugun:
                break
            if x.get("yon") == "geliyor" and kamera_izinli(o, kid):
                say[kid] = say.get(kid, 0) + 1
    kapilar = [k for k in [cihazlar.ana_kapi(), *kayit["kapilar"]] if kapi_izinli(o, k["id"])]
    kameralar = []
    for k in [cihazlar.ana_kamera(), *kayit["kameralar"]]:
        if not kamera_izinli(o, k["id"]):
            continue
        c = CANLI if k["id"] == cihazlar.ANA else EK.get(k["id"])
        bk = cihazlar.ANA_KAPI if k["id"] == cihazlar.ANA else k.get("kapi")
        kameralar.append({"id": k["id"], "ad": k["ad"], "calisma": cihazlar.calisma(k), "etkin": c is not None, "bugun": say.get(k["id"], 0),
                          "baglanti": c.durum.get("baglanti") if c else "kapalı", "kisi": c.durum.get("kisi") if c else 0,
                          "kapi": bk if any(x["id"] == bk for x in kapilar) else None})
    return {"kameralar": kameralar, "kapilar": [_kapi_durumu(k) for k in kapilar],
            "kayitlar": _kapi_kayitlari(o, n=8)}


def gun_gecisleri(gun):
    """Kayıt izle: bir günün (gun="hepsi": saklanan tüm günlerin, geçiş sayfaları için) tüm kameralardaki geçişleri (/api/canli yalnız son 300'ü verir) ve kamera listesi.
    kayit: kameranın Luxriot'ta sürekli kaydı var mı; yoksa yalnız geçişlerin kısa kayıtları izlenir. Yalnız yönetici."""
    with CANLI.kilit:
        L = [CANLI._gosterim(x) for x in CANLI.olaylar if gun in ("hepsi", x.get("tarih")) and x.get("yon") == "geliyor"]
    return {"olaylar": L, "kameralar": [{"id": k["id"], "ad": k["ad"], "kayit": bool(k.get("luxriot"))}
                                        for k in [cihazlar.ana_kamera(), *cihazlar.oku()["kameralar"]]]}


class _Yayin:
    """Uzun süren görüntü yayını: oturum kapanınca / yetki alınınca yazma kesilir (yayın bir kez açılınca sonsuza dek sürmesin)."""
    def __init__(self, h, kid=None):
        self.w, self.cerez, self.ip, self.kid, self.t = h.wfile, h._cerez(), h._ip, kid, time.monotonic()

    def write(self, b):
        if time.monotonic() - self.t > 2:
            self.t = time.monotonic()
            o = guvenlik.oturum_bak(self.cerez, self.ip)
            if not o or o["degismeli"] or not (yonetici_mi(o) if self.kid is None else kamera_izinli(o, self.kid)):
                raise ConnectionAbortedError("oturum ya da yetki bitti")
        return self.w.write(b)

    def flush(self):
        self.w.flush()


def cihaz_ozet():
    d = cihazlar.ozet()
    for k in d["kameralar"]:
        c = CANLI if k["id"] == cihazlar.ANA else EK.get(k["id"])
        k["aktif"] = c.durum.get("kaynak") if c and c.durum.get("baglanti") == "bağlı" else None
        k["baglanti"] = c.durum.get("baglanti") if c else ("kapalı" if not k.get("etkin") else "başlatılıyor")
    return d


def _luxriot_denetle(no, kaynak):
    """Seçilen türde Luxriot kullanılıyorsa bilgiler ve kamera numarası doğru mu?"""
    if arsiv.dene(no):
        return
    if kaynak == "luxriot":                       # kaydı yok; canlı yayını olabilir
        try:
            canli.tek_kare(no)
            return
        except OSError:
            pass
    raise ValueError(f"Luxriot'ta {no} numaralı kameranın görüntüsü bulunamadı. Numarayı kontrol edin"
                     + (" ya da “Yalnız RTSP” seçin." if kaynak == "hibrit" else "."))


def cihaz_kamera_hazirla(v):
    """Kilit alınmadan önce: kamera eklenirken / bağlantısı değişirken seçilen kaynaklara bir kez bağlanılır; yanlış bilgi
    kaydedilmez, boş bırakılan yayın adresi bulunup yazılır."""
    if v.get("islem") not in ("ekle", "guncelle") or (v["islem"] == "guncelle" and "kaynak" not in v):
        return v
    kid = v.get("id") if v["islem"] == "guncelle" else None
    if kid and cihazlar.kamera_bul(kid) is None:
        raise ValueError("Kamera bulunamadı.")
    kaynak, no, ayar = cihazlar.baglanti_formdan(v, kid)
    if kaynak != "rtsp":
        _luxriot_denetle(no, kaynak)
    if ayar:
        ayar = _rtsp_port(ayar)
        v = dict(v, rtsp=dict(v["rtsp"], ip=ayar[0], port=ayar[1], yol=canli.tek_kare_rtsp(ayar)[3]))
    return v


def _rtsp_port(ayar):
    """Port yazılmadıysa bulunur."""
    return ayar if ayar[1] else (ayar[0], rtsp.port_bul(ayar[0]), *ayar[2:])


def luxriot_kameralar():
    """Kamera ekleme listesi. Hata sayfada gösterilir (uyarı penceresi açılmasın)."""
    ekli = {k["luxriot"]: k["ad"] for k in [cihazlar.ana_kamera()] + cihazlar.oku()["kameralar"] if k.get("luxriot")}
    try:
        return {"kameralar": [dict(k, ekli=ekli.get(k["no"])) for k in arsiv.kameralar()]}
    except ValueError as e:
        return {"kameralar": [], "hata": str(e)}


def _luxriot_kameralari_yenile():
    for c in [CANLI, *list(EK.values())]:
        if c.kaynak in ("luxriot", "hibrit"):
            c.baglanti_yenile()


def luxriot_kaydet(v):
    """Luxriot sunucusu: bilgiler denenir, doğruysa şifreli kaydedilir ve Luxriot kullanan kameralar yeniden bağlanır."""
    if v.get("islem") == "kameralar":
        return luxriot_kameralar()
    if v.get("islem") == "sil":
        if v.get("onay") is not True:
            raise ValueError("Onay gerekli.")
        cihazlar.luxriot_silinebilir()
        ayarlar.guvenli_sil(("LUXRIOT_URL", "LUXRIOT_USER", "LUXRIOT_PASS"))
        arsiv.sunuculari_unut()
        oynat.baglanti_yenile()
        _luxriot_kameralari_yenile()
        return {}
    b = cihazlar.luxriot_formdan(v)
    degisti = b[0] != ayarlar.al("LUXRIOT_URL").rstrip("/")
    kayit = arsiv.dene(arsiv.ana_no(), b)
    if v.get("islem") == "kaydet":
        ayarlar.guvenli_kaydet(dict(zip(("LUXRIOT_URL", "LUXRIOT_USER", "LUXRIOT_PASS"), b)))
        oynat.baglanti_yenile()
        if degisti:
            arsiv.sunuculari_unut()
        try:
            arsiv.kameralar()                    # hangi kamera hangi sunucuda: kameralar bağlanmadan öğrenilsin
        except ValueError:
            pass
        _luxriot_kameralari_yenile()
    elif v.get("islem") != "dene":
        raise ValueError("Geçersiz işlem.")
    return {"kayit": kayit}


def cihaz_kamera(v):
    islem = v.get("islem")
    veri = {a: b for a, b in v.items() if a != "islem"}
    if islem == "ekle":
        sonuc = cihazlar.kamera_ekle(veri)
    elif islem == "guncelle":
        sonuc = cihazlar.kamera_guncelle(veri)
        if veri.get("id") == cihazlar.ANA and "kaynak" in veri:
            CANLI.luxriot = str(sonuc["luxriot"])
            CANLI.baglanti_yenile(sonuc["kaynak"])
    elif islem == "sil":
        cihazlar.kamera_sil(v.get("id"))
        guvenlik.atama_temizle("kameralar", v.get("id"))
        sonuc = {}
    else:
        raise ValueError("Geçersiz işlem.")
    kameralari_esitle()
    return {"id": sonuc.get("id")}


def cihaz_kapi_hazirla(v):
    """Kilit alınmadan önce: ZKTeco kapısı eklenirken cihaza bir kez bağlanılıp tanınır (kapı açılmaz)."""
    v = {a: b for a, b in v.items() if a != "_zk"}          # yalnız burada doldurulur
    if v.get("islem") == "ekle" and v.get("tur") == "zkteco":
        if not kapi.sistem_acik():
            raise ValueError("FaceID kapalı: kapı eklemek için önce açın.")
        ip, sifre = cihazlar.zkteco_formdan(v)
        v["_zk"] = (ip, sifre, zkteco.bilgi(ip, sifre))
    return v


def cihaz_kapi(v):
    """Kapı ekle / güncelle / sil. Eklenen kapı varsayılan olarak sadece elle açılır; "otomatik" yapılırsa bağlı
    ek kameradan tanınan yetkili kişi için kapi.otomatik_ac ile açılır."""
    islem = v.get("islem")
    if islem == "ekle":
        kam = v.get("kamera") or None
        if kam is not None and not any(k["id"] == kam for k in cihazlar.oku()["kameralar"]):
            raise ValueError("Bağlanacak kamera bulunamadı (ana kamera ana kapıya bağlıdır).")
        sonuc = cihazlar.zkteco_ekle(v, *v["_zk"]) if v.get("tur") == "zkteco" else cihazlar.kapi_ekle(v)
        if kam:
            cihazlar.kamera_guncelle({"id": kam, "kapi": sonuc["id"]})
    elif islem == "guncelle":
        sonuc = cihazlar.kapi_guncelle({a: b for a, b in v.items() if a != "islem"})
    elif islem == "sil":
        cihazlar.kapi_sil(v.get("id"))
        yetki.kapi_sil(v.get("id"))
        yetki.grup_kapi_sil(v.get("id"))
        guvenlik.atama_temizle("kapilar", v.get("id"))
        sonuc = {}
    else:
        raise ValueError("Geçersiz işlem.")
    kameralari_esitle()
    return sonuc


def saklama_kaydet(v):
    ayarlar.guvenli_kaydet(cihazlar.saklama_formdan(v))
    canli.ayar_yenile()
    return cihazlar.saklama_ozet()


def bolge_kaydet(v):
    ayarlar.guvenli_kaydet({"FACEID_ILGI_BOLGE": cihazlar.bolge_formdan(v.get("bolge"))})
    canli.ayar_yenile()
    return {}


def kamera_dene(v):
    yol = port = None
    if v.get("rtsp") is not None:
        ayar = cihazlar.rtsp_formdan(v["rtsp"], v.get("id"))
        cihazlar._rtsp_tekrar(ayar, v.get("id"))
        ayar = _rtsp_port(ayar)
        port = ayar[1]
        jpg, w, h, yol = canli.tek_kare_rtsp(ayar)
    else:
        jpg, w, h = canli.tek_kare(v.get("luxriot"))
    return {"yol": yol, "port": port, "resim": "data:image/jpeg;base64," + base64.b64encode(jpg).decode("ascii"), "genislik": w, "yukseklik": h}


def kapi_elle(v):
    """Kapı kartındaki "Aç" düğmesi (onaylı). Ek kapılar yalnızca buradan açılır."""
    r = kapi.elle_ac(v.get("kapi"), v.get("onay"), v.get("_kullanici"))
    if r["durum"] == "gonderildi":
        with _kilit:
            cihazlar.zkteco_denendi(v.get("kapi"))
    return r


def _oku(yol, bos):
    return json.loads(yol.read_text(encoding="utf-8")) if yol.exists() else bos


def _yaz(yol, d):
    yol.parent.mkdir(parents=True, exist_ok=True)
    gecici = yol.with_suffix(".tmp")
    gecici.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
    gecici.replace(yol)


def _kisiler():
    return _oku(birlestir.KISILER, {"kisiler": []})


def _isim_dogrula(isim, d, haric=None):
    isim = " ".join(str(isim or "").split())
    if not 1 <= len(isim) <= 60 or isim.startswith("__"):
        raise ValueError("İsim 1–60 karakter olmalı.")
    if any(k["isim"].casefold() == isim.casefold() and k["isim"] != haric for k in d["kisiler"]):
        raise ValueError(f"{isim} zaten listede.")
    return isim


def durum():
    g = _oku(birlestir.KOK / "gecisler.json", {"gecisler": [], "atlanan": 0, "gizlenen": 0, "model": "-"})
    d = _kisiler()
    e = _oku(birlestir.ETIKETLER, {})
    for k in d["kisiler"]:
        benim = [x for x in g["gecisler"] if x["etiket"] == k["isim"]]
        k["sayi"] = len(benim)
        k["gunler"] = len({x["tarih"] for x in benim})
        k["son"] = max((x["ilk_t"] for x in benim), default=None)
        k["bekleyen"] = sum(1 for x in g["gecisler"] if not x["etiket"] and x["tanindi"] and x["tanindi"][0] == k["isim"])
        kapak = next((x for x in benim if x["anahtar"] == k.get("kapak")), None)
        en_iyi = kapak or (max(benim, key=lambda x: (x.get("gen", 0), x["kullanilan"])) if benim else None)
        k["resim"] = (en_iyi.get("net") or en_iyi["resim"]) if en_iyi else None
        kendi = {a: r for a, r in g.get("kapaklar", {}).items() if e.get(a) == k["isim"]}   # 30 günü geçmiş, saklanan profil resmi
        if k.get("kapak") in kendi:
            k["resim"] = kendi[k["kapak"]]
        elif not k["resim"] and kendi:
            k["resim"] = next(iter(kendi.values()))
    canli_olaylar = CANLI.ozet()["olaylar"]           # son 300: sadece kayıtsızlar listesi için (24 saatlik)
    kisi_canli = CANLI.kisi_olaylari()                # kişi sayıları/listeleri: tüm geçişler
    kayitsizlar = []
    for o in canli_olaylar:      # tanınmamış (isim yok / güven eşiğin altında) ya da yanlış kişi sanılmış (gerçek kişi
        # seçilmemiş) ve yüz imzası hâlâ duran geçişler: yeni kişi eklerken görsel olarak seçilebilir
        if (o.get("yon") == "geliyor" and o.get("yuz_sayisi") and not o.get("gercek") and (o.get("klip") or o.get("resim"))
                and ((o.get("kontrol") in (None, "kayitsiz") and not o.get("isim")) or o.get("kontrol") == "yanlis")
                and (canli.KLASOR / "imza" / f"{o['id']}.npy").is_file()):
            kayitsizlar.append(o)
    for k in d["kisiler"]:
        # gercek = kullanıcının onayladığı kişi. Tanınmayan geçiş sonradan bu kişiye işaretlenince kontrol "yanlis" olur
        # (tahmin "tanınmadı" idi); bu da kişinin geçişidir.
        kisi_olaylari = kisi_canli.get(k["isim"], [])
        k["canli"] = [o for o in kisi_olaylari if o.get("resim")]
        k["sayi"] += len(kisi_olaylari)
        k["gunler"] = len({x["tarih"] for x in g["gecisler"] if x["etiket"] == k["isim"]}
                          | {o["tarih"] for o in kisi_olaylari})
        k["son"] = max([k["son"] or 0, *(o["t"] for o in kisi_olaylari)]) or None
        try:
            k["sablon"] = sablon.ozet(k["isim"])
        except Exception:                          # noqa: BLE001
            k["sablon"] = None
        if not k.get("resim"):
            kisi_olayi = next((o for o in kisi_olaylari if o.get("resim")), None)
            if kisi_olayi:
                k["resim"] = kisi_olayi["resim"]
    return {"kisiler": d["kisiler"], "gecisler": g["gecisler"], "kayitsizlar": kayitsizlar,
            "kayitsiz_saat": canli.KAYITSIZ_SAAT, "atlanan": g["atlanan"],
            "gizlenen": g.get("gizlenen", 0), "model": g["model"], "KULLANILMAYACAK": YOK,
            "yok_toplam": sum(1 for v in e.values() if v == YOK),
            "silinecek": sum(len(v) for v in temizlik.silinecekler().values())}


def kisi_ekle(v):
    d = _kisiler()
    isim = _isim_dogrula(v.get("isim"), d)
    d["kisiler"].append({"isim": isim, "eklenme": datetime.now().isoformat(timespec="seconds")})
    d["kisiler"].sort(key=lambda k: k["isim"].casefold())
    _yaz(birlestir.KISILER, d)


def kisi_adlandir(v):
    """İsim değişir, işaretler yeni isimle KORUNUR (silip yeniden eklemek işaretleri kaybettirir)."""
    yetki.degistirilebilir()                 # yetki/takvim dosyası okunamıyorsa hiçbir şeyi değiştirmeden dur
    eski = v.get("eski")
    d = _kisiler()
    k = next((k for k in d["kisiler"] if k["isim"] == eski), None)
    if k is None:
        raise ValueError("Kişi bulunamadı.")
    yeni = _isim_dogrula(v.get("yeni"), d, haric=eski)
    k["isim"] = yeni
    d["kisiler"].sort(key=lambda k: k["isim"].casefold())
    _yaz(birlestir.KISILER, d)
    CANLI.kisi_adlandir(eski, yeni)          # canlı geçişler ve öğrenilen yüz imzaları da yeni ada geçer
    takvim.kisi_adlandir(eski, yeni)
    yetki.kisi_adlandir(eski, yeni)
    yetki.grup_kisi_adlandir(eski, yeni)
    e = _oku(birlestir.ETIKETLER, {})
    _yaz(birlestir.ETIKETLER, {a: (yeni if b == eski else b) for a, b in e.items()})
    birlestir.calistir()


def kisi_sil(v):
    yetki.degistirilebilir()                 # yetki/takvim dosyası okunamıyorsa hiçbir şeyi değiştirmeden dur
    isim = v.get("isim")
    d = _kisiler()
    d["kisiler"] = [k for k in d["kisiler"] if k["isim"] != isim]
    _yaz(birlestir.KISILER, d)
    takvim.kisi_sil(isim)
    yetki.kisi_sil(isim)
    yetki.grup_kisi_sil(isim)
    e = _oku(birlestir.ETIKETLER, {})
    _yaz(birlestir.ETIKETLER, {a: b for a, b in e.items() if b != isim})   # o kişinin işaretleri kalkar
    birlestir.calistir()


def kapak(v):
    d = _kisiler()
    k = next((k for k in d["kisiler"] if k["isim"] == v.get("isim")), None)
    if k is None:
        raise ValueError("Kişi bulunamadı.")
    k["kapak"] = v.get("anahtar")
    _yaz(birlestir.KISILER, d)


def etiketle(v):
    """Tek ({anahtar, isim}) ya da toplu ({anahtarlar: [...], isim}) işaret. isim=null: işareti kaldır."""
    anahtarlar = v.get("anahtarlar") or [v.get("anahtar")]
    isim = v.get("isim")
    kisiler = {k["isim"] for k in _kisiler()["kisiler"]}
    if isim is not None and isim != YOK and isim not in kisiler:
        raise ValueError("Önce kişiyi listeye ekleyin.")
    e = _oku(birlestir.ETIKETLER, {})
    for a in anahtarlar:
        if not isinstance(a, str) or "#" not in a:
            raise ValueError("Geçersiz geçiş.")
        if isim is None:
            e.pop(a, None)
        else:
            e[a] = isim
    _yaz(birlestir.ETIKETLER, e)
    birlestir.calistir()   # yeni işlenen günler de dahil olsun (geçişler bellekte önbellekli)


def temizle(v):
    temizlik.kullanilmayacaklari_sil()
    birlestir.calistir()


SAYFA = Path(__file__).with_name("etiket.html")   # arayüz (her istekte okunur)
def canli_isaretle(v):
    gecerli = {k["isim"] for k in _kisiler()["kisiler"]} | {canli.KAYITSIZ, canli.KOTU, canli.YUZSUZ, None}
    if v.get("kisi") not in gecerli or v.get("gercek") not in gecerli:
        raise ValueError("Bilinmeyen kişi.")
    CANLI.olay_isaretle(v)


def canli_yeni_kisi(v):
    d = _kisiler()
    isim = _isim_dogrula(v.get("isim"), d)
    idler = v.get("idler")
    if not isinstance(idler, list) or not 1 <= len(idler) <= 100 or any(not isinstance(i, str) or len(i) > 40 for i in idler):
        raise ValueError("Bir veya daha fazla kayıtsız geçiş seçin.")
    return CANLI.yeni_kisi_ekle(isim, idler)


def kapi_ac(v):
    """Arayüzdeki "Kapıyı aç" düğmesi. Sadece ana kapı; bekleme kilidi ve mod (deneme/aktif) kapi.py'de."""
    if v.get("onay") is not True:
        raise ValueError("Onay gerekli.")
    return kapi.tetikle(None, None, kaynak="elle", kullanici=v.get("_kullanici"))


def yetki_ozet():
    """Yetkiler sayfası: kişiler × kapılar. izin: kapı id -> o kapıdan otomatik girebilen kişiler."""
    kisiler = [k["isim"] for k in _kisiler()["kisiler"]]
    d = yetki.oku()
    c = cihazlar.ozet()
    kapilar = []
    for k in c["kapilar"]:
        kural = yetki.kapi_kurali(k["id"], d)
        kameralar = [m["ad"] for m in c["kameralar"] if m.get("kapi") == k["id"]]
        kapilar.append({"id": k["id"], "ad": k["ad"], "mod": k.get("mod", "elle"), "etkin": k.get("etkin", True),
                        "sabit": bool(k.get("sabit")), "herkes": kural["herkes"], "kameralar": kameralar})
    saatler = takvim.oku()["kisiler"]
    gruplar = yetki.gruplar_oku()
    grup_izin = {}                          # kapı -> kişi -> onu veren grup adları
    for g in gruplar:
        for kid in g["kapilar"]:
            for i in g["uyeler"]:
                if i in d["kisiler"] and d["kisiler"][i].get(kid, {}).get("tur") == "yasak":
                    continue
                grup_izin.setdefault(kid, {}).setdefault(i, []).append(g["ad"])
    return {"kisiler": kisiler, "kapilar": kapilar, "gruplar": gruplar, "grup_izin": grup_izin,
            "kural": {i: {k["id"]: kr for k in kapilar if (kr := yetki.kisi_kurali(i, k["id"], d, saatler))} for i in kisiler},
            "izin": {k["id"]: yetki.izinliler(k["id"], kisiler, d) for k in kapilar}}


def _grup_baglam():
    return [k["id"] for k in cihazlar.ozet()["kapilar"]], {k["isim"] for k in _kisiler()["kisiler"]}


def grup_islem(v):
    islem = v.get("islem")
    kapi_idleri, isimler = _grup_baglam()
    if islem == "ekle":
        yetki.grup_ekle(v, kapi_idleri, isimler)
    elif islem == "guncelle":
        yetki.grup_guncelle(v, kapi_idleri, isimler)
    elif islem == "sil":
        yetki.grup_sil(v.get("id"))
    elif islem == "uye":
        yetki.grup_uye(v.get("id"), v.get("isim"), v.get("uye"), isimler)
    else:
        raise ValueError("Geçersiz işlem.")
    return yetki_ozet()


def _yetki_kapi(kid):
    if kid != cihazlar.ANA_KAPI and cihazlar.kapi_bul(kid) is None:
        raise ValueError("Kapı bulunamadı.")
    return kid


def yetki_ayarla(v):
    kid = _yetki_kapi(v.get("kapi"))
    bilinen = {k["isim"] for k in _kisiler()["kisiler"]}
    isimler = v.get("isimler")
    if not isinstance(isimler, list) or not isimler or any(i not in bilinen for i in isimler):
        raise ValueError("Kişi bulunamadı.")
    yetki.ayarla(kid, isimler, v.get("izin"))
    return yetki_ozet()


def yetki_kisi(v):
    """Kişi penceresi: {isimler, kurallar: {kapı: {tur, hafta}}, ekle: [departman], cikar: [departman]}."""
    bilinen, isimler = {k["isim"] for k in _kisiler()["kisiler"]}, v.get("isimler")
    if not isinstance(isimler, list) or not isimler or any(i not in bilinen for i in isimler):
        raise ValueError("Kişi bulunamadı.")
    kurallar = v.get("kurallar") or {}
    if not isinstance(kurallar, dict):
        raise ValueError("Geçersiz değer.")
    for kid in kurallar:
        _yetki_kapi(kid)
    ekle, cikar = v.get("ekle") or [], v.get("cikar") or []
    yetki.degistirilebilir()
    yetki.grup_uyelikleri(isimler, ekle, cikar, uygula=False)
    if kurallar:
        yetki.kisi_ayarla(isimler, kurallar)
    yetki.grup_uyelikleri(isimler, ekle, cikar)
    return yetki_ozet()


def yetki_herkes(v):
    yetki.herkes_ayarla(_yetki_kapi(v.get("kapi")), v.get("herkes"), [k["isim"] for k in _kisiler()["kisiler"]])
    return yetki_ozet()


def takvim_ozet():
    d = takvim.oku()
    return dict(d, gunler=list(takvim.GUNLER), en_cok=takvim.EN_COK_ARALIK, simdi_acik=takvim.sistem_calisir(),
                sonraki=takvim.sonraki_acilis())


def takvim_genel(v):
    takvim.genel_ayarla(v.get("gunler"))
    CANLI.takvim_degisti()
    return takvim_ozet()


def hesap_ozet(h):
    """Kişinin kendi hesabı (standart kullanıcı ve şifresini belirlememiş herkes bunu görür)."""
    return {"ben": h._oturum["ad"], "rol": h._oturum["rol"], "bitis": h._oturum["bitis"],
            "kural": {"min_sifre": guvenlik.MIN_SIFRE, "oturum_saat": guvenlik.OTURUM_SAAT, "bosta_dakika": guvenlik.BOSTA_DAKIKA,
                      "kilit_hata": guvenlik.KILIT_HATA, "kilit_dakika": guvenlik.KILIT_DAKIKA}}


def _cihaz_adlari():
    d = cihazlar.oku()
    return {"kameralar": [{"id": k["id"], "ad": k["ad"]} for k in [cihazlar.ana_kamera(), *d["kameralar"]]],
            "kapilar": [{"id": k["id"], "ad": k["ad"]} for k in [cihazlar.ana_kapi(), *d["kapilar"]]]}


def _atama_formdan(v):
    """Rol açıkça seçilmeli; atanan her kamera / kapı kayıtlı olmalı."""
    rol = v.get("rol")
    if rol not in guvenlik.ROLLER:
        raise ValueError("Kullanıcı türünü seçin.")
    if rol == "yonetici":
        return rol, [], []
    adlar, sonuc = _cihaz_adlari(), []
    for tur in ("kameralar", "kapilar"):
        L, var = v.get(tur) or [], {k["id"] for k in adlar[tur]}
        if not isinstance(L, list) or any(not isinstance(x, str) or x not in var for x in L):
            raise ValueError("Seçilen kamera ya da kapı bulunamadı. Sayfayı yenileyin.")
        sonuc.append(sorted(set(L)))
    return rol, *sonuc


def yonetici_ozet(h):
    return {**hesap_ozet(h), "yoneticiler": guvenlik.liste(), "cihazlar": _cihaz_adlari(),
            "denetim": guvenlik.son_denetim(80),
            "ag": {"dinle": DINLE, "https": TLS or (IIS and h._https()), "adres": ADRESLER, "iis": IIS}}


def yonetici_islem(h, v):
    """Yönetici ekle / sil / kilit aç / başkasının şifresini sıfırla: kendi şifresiyle yeniden doğrulama ister.
    Kendi şifresini değiştirme: mevcut şifreyi ister."""
    ben, ip, islem = h._oturum["ad"], h._ip, v.get("islem")
    if islem == "sifre":
        if not guvenlik.sifre_dogru(ben, v.get("eski")):
            guvenlik.denetim("yeniden_dogrulama_hatali", ad=ben, ip=ip, islem=islem)
            if guvenlik.onay_hatasi(h._cerez()):
                raise PermissionError("Çok fazla hatalı şifre: oturum kapatıldı.")
            raise PermissionError("Mevcut şifre hatalı.")
        if v.get("yeni") != v.get("yeni2"):
            raise ValueError("Yeni şifre ile tekrarı aynı değil.")
        guvenlik.sifre_belirle(ben, v.get("yeni"), ben, ip, haric=h._cerez())   # bu oturum açık kalır, diğerleri kapanır
        h._oturum = guvenlik.oturum(h._cerez(), ip) or h._oturum
        return yonetici_ozet(h) if yonetici_mi(h._oturum) else hesap_ozet(h)
    if not yonetici_mi(h._oturum):
        guvenlik.denetim("yetki_reddi", ad=ben, ip=ip, yol="/api/yonetici", islem=str(islem)[:20])
        raise PermissionError("Bu işlem için yönetici olmalısınız.")
    if islem not in ("ekle", "sil", "kilit", "sifirla", "atama"):
        raise ValueError("Bilinmeyen işlem.")
    if h._oturum.get("degismeli"):
        raise ValueError("Önce kendi şifrenizi belirleyin.")
    if not guvenlik.sifre_dogru(ben, v.get("onay")):
        guvenlik.denetim("yeniden_dogrulama_hatali", ad=ben, ip=ip, islem=islem)
        if guvenlik.onay_hatasi(h._cerez()):
            raise PermissionError("Çok fazla hatalı şifre: oturum kapatıldı.")
        raise PermissionError("Onay için yazdığınız kendi şifreniz hatalı.")
    if islem in ("ekle", "sifirla") and v.get("sifre") != v.get("sifre2"):
        raise ValueError("Şifre ile tekrarı aynı değil.")
    if islem == "ekle":
        rol, kam, kap = _atama_formdan(v)
        guvenlik.yonetici_ekle(v.get("ad"), v.get("sifre"), ben, ip, rolu=rol, kameralar=kam, kapilar=kap)
    elif islem == "atama":
        if str(v.get("ad", "")).casefold() == ben.casefold():
            raise ValueError("Kendi yetkinizi değiştiremezsiniz (başka bir yönetici değiştirebilir).")
        guvenlik.atama_ayarla(v.get("ad"), *_atama_formdan(v), ben, ip)
    elif islem == "sil":
        if str(v.get("ad", "")).casefold() == ben.casefold():
            raise ValueError("Kendinizi silemezsiniz (başka bir yönetici silebilir).")
        guvenlik.yonetici_sil(v.get("ad"), ben, ip)
    elif islem == "kilit":
        guvenlik.kilit_ac(v.get("ad"), ben, ip)
    else:
        if str(v.get("ad", "")).casefold() == ben.casefold():
            raise ValueError("Kendi şifreniz için “Şifremi değiştir” bölümünü kullanın.")
        guvenlik.sifre_belirle(v.get("ad"), v.get("sifre"), ben, ip)
    return yonetici_ozet(h)


GUVENLIK_ISLEM = {"/api/yonetici": yonetici_islem}


ISLEMLER = {"/api/grup": grup_islem, "/api/yetki": yetki_ayarla, "/api/yetki/herkes": yetki_herkes, "/api/yetki/kisi": yetki_kisi, "/api/takvim/genel": takvim_genel, "/api/kapi/esik": lambda v: kapi.esik_ayarla(v.get("bekleme_sn"), v.get("min_guven")), "/api/sistem": lambda v: CANLI.sistem_ayarla(v.get("acik")), "/api/kapi/mod": lambda v: kapi.mod_ayarla(v.get("mod")), "/api/kapi/ac": kapi_ac, "/api/canli/isaretle": canli_isaretle, "/api/canli/cizgi": lambda v: kamera_sec(v.get("k")).cizgi_ayarla(v.get("cizgi"), v.get("yon")),
            "/api/cihaz/kamera": cihaz_kamera, "/api/cihaz/kapi": cihaz_kapi, "/api/kapi/elle": kapi_elle,
            "/api/kamera/dene": kamera_dene, "/api/luxriot": luxriot_kaydet,
            "/api/saklama": saklama_kaydet, "/api/canli/bolge": bolge_kaydet,
            "/api/kisi": kisi_ekle, "/api/kisi_adlandir": kisi_adlandir, "/api/kisi_sil": kisi_sil, "/api/canli/yeni-kisi": canli_yeni_kisi,
            "/api/kapak": kapak, "/api/etiket": etiketle, "/api/temizle": temizle}


class Isleyici(SimpleHTTPRequestHandler):
    server_version = "FaceID"             # "SimpleHTTP/0.6 Python/3.11" sürüm bilgisi verilmesin
    sys_version = ""
    timeout = 120                         # yavaş bağlantı iş parçacığı tutmasın (oturumsuzlar için daha kısa: Sunucu)

    # ---- her isteğin başında: Host kontrolü + oturum
    def _hazirla(self):
        self._nonce = secrets.token_urlsafe(16)
        self._cerez_yaz = None
        self._ip = self._istemci_ip()
        self._oturum = None
        if self.headers.get("Host", "").lower() not in _IZINLI_HOST:
            adres = f"{ADRESLER[0]}" if IIS and ADRESLER else f"{SEMA}://127.0.0.1:{PORT}/"
            self._yanit(421, f"Bu adres kabul edilmiyor. Arayüzü {adres} ile açın.")
            return False
        self._oturum = guvenlik.oturum(self._cerez(), self._ip)
        if self._oturum:
            self.server.tanindi(self.connection)        # açık oturum: canlı yayın uzun sürebilir
        return True

    def send_error(self, code, message=None, explain=None):
        """Python'un hazır HTML hata sayfası yerine kısa düz metin (bozuk istek, desteklenmeyen yöntem)."""
        self.close_connection = True
        self._yanit(code, "Bu istek desteklenmiyor." if code == 501 else "Geçersiz istek.")

    def _istemci_ip(self):
        """Gerçek istemci IP'si: IIS arkasında bağlantı hep 127.0.0.1'den gelir, istemci X-Forwarded-For'un SON
        değeridir (IIS ekler; istemcinin kendi yazdığı değerler solda kalır). Doğrudan bağlantıda soket adresi."""
        ip = self.client_address[0]
        if IIS and ip in ("127.0.0.1", "::1"):
            xff = self.headers.get("X-Forwarded-For", "")
            ip = (_ip_temizle(xff.split(",")[-1]) if xff.strip() else None) or ip
        return ip

    def _https(self):
        """IIS arkasında istek HTTPS ile mi geldi (IIS'in ilettiği başlıklardan)."""
        if not IIS:
            return TLS
        return (self.headers.get("X-Forwarded-Proto", "").lower() == "https"
                or self.headers.get("X-ARR-SSL") is not None
                or self.headers.get("Origin", "").startswith("https://"))

    def _cerez(self):
        c = SimpleCookie()
        try:
            c.load(self.headers.get("Cookie", ""))
        except CookieError:
            return None
        m = c.get(CEREZ)
        return m.value if m else None

    def _kaynak_dogru(self, csrf):
        origin = self.headers.get("Origin", "")
        fetch_site = self.headers.get("Sec-Fetch-Site")
        token = self.headers.get("X-FaceID-CSRF", "")
        return (origin in _IZINLI_ORIGIN and (fetch_site is None or fetch_site == "same-origin") and bool(csrf)
                and hmac.compare_digest(token.encode("utf-8"), csrf.encode("ascii")))

    def _govde(self, sinir):
        try:
            n = int(self.headers.get("Content-Length", 0))
        except ValueError:
            n = 0
        if n < 0 or n > sinir:
            raise ValueError("İstek çok büyük.")
        try:
            v = json.loads(self.rfile.read(n) or b"{}")
            json.dumps(v, ensure_ascii=False).encode("utf-8")     # yarım vekil karakterler kayıt dosyalarına yazılamaz
        except (ValueError, RecursionError):                       # ayrıştırıcının iç hata metni istemciye gitmesin
            raise ValueError("Geçersiz istek.") from None
        if not isinstance(v, dict):
            raise ValueError("Geçersiz istek.")
        return v

    def _yonlendir(self, yer):
        self.send_response(303)
        self.send_header("Location", yer)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def _sayfa(self, yol, degerler):
        s = yol.read_text(encoding="utf-8")
        for k, v in degerler.items():
            s = s.replace(k, v)
        return self._yanit(200, s.replace("<script>", f'<script nonce="{self._nonce}">'), "text/html; charset=utf-8")

    def do_HEAD(self):
        self._nonce = ""
        self._yanit(405, "yok")

    def list_directory(self, path):          # klasör listesi asla
        self._yanit(404, "yok")
        return None

    def do_GET(self):
        if not self._hazirla():
            return None
        yol = urlparse(self.path).path
        if yol == "/api/saglik":                       # izle.ps1 / ac.ps1: sadece "çalışıyor" bilgisi, veri yok
            return self._yanit(200, '{"ok": true}', "application/json; charset=utf-8")
        if yol == "/giris":
            if self._oturum:
                return self._yonlendir("/")
            return self._sayfa(GIRIS_SAYFA, {"__FACEID_CSRF_TOKEN__": _GIRIS_CSRF})
        if not self._oturum:
            if yol in ("/", "/etiket"):
                return self._yonlendir("/giris")
            return self._yanit(401, "Oturum gerekli. Lütfen giriş yapın.")
        return self._get_yetkili()

    def _yetki_yok(self, yol, hedef=None):
        guvenlik.denetim("yetki_reddi", ad=self._oturum["ad"], ip=self._ip, yol=yol[:60], hedef=hedef)
        return self._yanit(403, "Bu işlem için yetkiniz yok.")

    def _get_yetkili(self):
        u = urlparse(self.path)
        kid = (parse_qs(u.query).get("k") or [None])[0]
        dosya = unquote(u.path)
        if self._oturum["degismeli"] and u.path not in DEGISMELI_GET:
            return self._yanit(403, "Önce kendi şifrenizi belirleyin.")
        if not yonetici_mi(self._oturum):               # varsayılan: ret
            if u.path in KAMERA_YOLLARI and not kamera_izinli(self._oturum, kid):
                return self._yetki_yok(u.path, str(kid or cihazlar.ANA)[:40])
            if u.path not in STANDART_GET and not dosya_izinli(self._oturum, dosya):
                return self._yetki_yok(u.path)
        if self.path in ("/", "/etiket"):
            return self._sayfa(SAYFA, {"__FACEID_CSRF_TOKEN__": self._oturum["csrf"],
                                       "__FACEID_KULLANICI__": html_kacis.escape(self._oturum["ad"]),
                                       "__FACEID_ROL__": self._oturum["rol"],
                                       "__FACEID_DEGISMELI__": "1" if self._oturum.get("degismeli") else "0"})
        if self.path == "/api/yoneticiler":
            return self._yanit(200, json.dumps(yonetici_ozet(self), ensure_ascii=False), "application/json; charset=utf-8")
        if self.path == "/api/hesap":
            return self._yanit(200, json.dumps(hesap_ozet(self), ensure_ascii=False), "application/json; charset=utf-8")
        if self.path == "/api/izleme":
            return self._yanit(200, json.dumps(izleme_ozet(self._oturum), ensure_ascii=False), "application/json; charset=utf-8")
        if self.path == "/api/sistem":
            s = CANLI.sistem()
            if not yonetici_mi(self._oturum):
                s = {"acik": s["acik"], "uyarilar": []}
            return self._yanit(200, json.dumps(s, ensure_ascii=False), "application/json; charset=utf-8")
        if self.path == "/api/yetki":
            return self._yanit(200, json.dumps(yetki_ozet(), ensure_ascii=False), "application/json; charset=utf-8")
        if self.path == "/api/takvim":
            return self._yanit(200, json.dumps(takvim_ozet(), ensure_ascii=False), "application/json; charset=utf-8")
        if u.path == "/api/canli" and yonetici_mi(self._oturum) and parse_qs(u.query).get("hepsi"):
            return self._yanit(200, json.dumps(CANLI.ozet(), ensure_ascii=False), "application/json; charset=utf-8")
        if u.path == "/canli/kare.jpg":
            try:
                b = kamera_sec(kid).kucuk_kare()
            except ValueError:
                b = None
            return self._ikili(b, "image/jpeg") if b else self._yanit(404, "görüntü yok")
        if u.path == "/api/canli":
            try:
                c = kamera_sec(kid)
            except ValueError as e:
                return self._yanit(404, str(e))
            return self._yanit(200, json.dumps(canli_ozet(self._oturum, c), ensure_ascii=False), "application/json; charset=utf-8")
        if u.path == "/api/cihazlar":
            return self._yanit(200, json.dumps(cihaz_ozet(), ensure_ascii=False), "application/json; charset=utf-8")
        if u.path == "/canli/akis.mjpg":
            try:
                c = kamera_sec(kid)
            except ValueError as e:
                return self._yanit(404, str(e))
            self.send_response(200)
            self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=kare")
            self.end_headers()
            try:
                c.mjpeg(_Yayin(self, c.kid), lambda: not c._calis)
            except (ConnectionError, OSError):
                pass                       # tarayıcı sekmesi kapandı
            return None
        if u.path == "/api/arsiv/gecisler":
            return self._yanit(200, json.dumps(gun_gecisleri((parse_qs(u.query).get("gun") or [""])[0]), ensure_ascii=False),
                               "application/json; charset=utf-8")
        if self.path.startswith("/arsiv/akis.mjpg") or self.path.startswith("/api/arsiv/konum"):
            return self._arsiv()
        if self.path == "/api/durum":
            return self._yanit(200, json.dumps(durum(), ensure_ascii=False), "application/json; charset=utf-8")
        if ".." in dosya or "\\" in dosya or "\x00" in dosya or not _DOSYA_DESEN.fullmatch(dosya):
            return self._yanit(404, "yok")
        # Resimler tarayıcıda (yalnız bu kullanıcıya, "private") bir süre tutulur: no-store iken liste her çizildiğinde ve
        # sayfa değiştikçe aynı yüz resimleri yeniden indirilir. Canlı yüz/kayıt kareleri kimliğe bağlı, değişmez;
        # arşiv resmi yeniden üretilebildiği için 1 saat. Süresi dolunca Last-Modified ile doğrulanır (304).
        self._onbellek = ("private, max-age=86400" if dosya.endswith(".jpg") and dosya.startswith("/canli/")
                          else "private, max-age=3600" if dosya.startswith("/tani/") else None)
        return super().do_GET()

    def _arsiv(self):
        """Kayıt izleme: /arsiv/akis.mjpg?k=<kamera>&o=<oturum>&t=<ms>&hiz=1[&tek=1], /api/arsiv/konum?o=<oturum>"""
        u = urlparse(self.path)
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        oturum = q.get("o", "")[:40]
        if u.path == "/api/arsiv/konum":
            return self._yanit(200, json.dumps(oynat.konum(oturum), ensure_ascii=False), "application/json; charset=utf-8")
        try:
            t = int(q["t"])
            hiz = float(q.get("hiz", 1))
        except (KeyError, ValueError):
            return self._yanit(400, "t gerekli")
        kid = q.get("k") or cihazlar.ANA
        no = next((k.get("luxriot") for k in [cihazlar.ana_kamera(), *cihazlar.oku()["kameralar"]] if k["id"] == kid), None)
        if not no:
            return self._yanit(404, "Bu kameranın Luxriot kaydı yok.")
        self.send_response(200)
        self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=kare")
        self.end_headers()
        try:
            oynat.akis(_Yayin(self), oturum, t, hiz, tek=q.get("tek") == "1", kamera=no)
        except (ConnectionError, OSError):
            pass
        return None

    def _guvenlik_post(self):
        yol = self.path
        acik = yol == "/api/giris"
        if not acik and not self._oturum:
            return self._yanit(401, "Oturum süresi doldu. Lütfen yeniden giriş yapın.")
        if not self._kaynak_dogru(_GIRIS_CSRF if acik else self._oturum["csrf"]):
            return self._yanit(403, "İstek kaynağı doğrulanamadı. Sayfayı yenileyip tekrar deneyin.")
        json_tur = "application/json; charset=utf-8"
        if acik and IIS and not self._https() and not self.headers.get("Origin", "").startswith(("http://127.0.0.1:", "http://localhost:")):
            return self._yanit(403, "Güvenli bağlantı gerekli: adresi https:// ile açın. (Şifrenizi az önce http ile yazdıysanız değiştirin.)")
        try:
            v = self._govde(20_000)
            if yol == "/api/giris":
                belirtec, _, ad = guvenlik.giris(v.get("ad"), v.get("sifre"), self._ip)
                guvenlik.oturum_kapat(self._cerez())          # varsa eski oturum (oturum sabitlemeye karşı yenisi verilir)
                self._cerez_yaz = belirtec
                return self._yanit(200, json.dumps({"ok": True, "ad": ad}, ensure_ascii=False), json_tur)
            if yol == "/api/cikis":
                guvenlik.oturum_kapat(self._cerez())
                guvenlik.denetim("cikis", ad=self._oturum["ad"], ip=self._ip)
                self._cerez_yaz = ""
                self._onbellek_sil = True           # ortak bilgisayarda yüz resimleri tarayıcı önbelleğinde kalmasın
                return self._yanit(200, '{"ok": true}', json_tur)
            return self._yanit(200, json.dumps(GUVENLIK_ISLEM[yol](self, v), ensure_ascii=False), json_tur)
        except PermissionError as e:
            if not guvenlik.oturum(self._cerez(), self._ip) and not acik:
                self._cerez_yaz = ""
                return self._yanit(401, str(e))
            return self._yanit(403, str(e))
        except ValueError as e:
            return self._yanit(400, str(e))

    def do_POST(self):
        if not self._hazirla():
            return None
        if self.path in ("/api/giris", "/api/cikis") or self.path in GUVENLIK_ISLEM:
            return self._guvenlik_post()
        islem = ISLEMLER.get(self.path)
        if islem is None:
            return self._yanit(404, "yok")
        if not self._oturum:
            return self._yanit(401, "Oturum süresi doldu. Lütfen yeniden giriş yapın.")
        if not self._kaynak_dogru(self._oturum["csrf"]):
            return self._yanit(403, "İstek kaynağı doğrulanamadı. Sayfayı yenileyip tekrar deneyin.")
        if self._oturum.get("degismeli"):
            return self._yanit(403, "Önce kendi şifrenizi belirleyin.")
        if not yonetici_mi(self._oturum) and self.path not in STANDART_POST:       # varsayılan: ret
            return self._yetki_yok(self.path)
        try:
            govde = self._govde(1_000_000)
            hedef = None
            if self.path in KAPI_YOLLARI:
                kid = _istenen_kapi(self.path, govde)
                hedef = _kapi_adi(kid)
                if not kapi_izinli(self._oturum, kid):
                    return self._yetki_yok(self.path, hedef)
                govde["_kullanici"] = self._oturum["ad"]        # istemcinin yazdığı değer her zaman ezilir
            guvenlik.denetim("islem", ad=self._oturum["ad"], ip=self._ip, yol=self.path, hedef=hedef)   # kim, ne zaman, ne değiştirdi
            if self.path in ("/api/kapi/ac", "/api/kapi/elle", "/api/kamera/dene", "/api/luxriot"):   # ağ işi: diğer kayıtları bekletmesin
                sonuc = islem(govde)
            else:
                if self.path == "/api/cihaz/kamera":
                    govde = cihaz_kamera_hazirla(govde)
                elif self.path == "/api/cihaz/kapi":
                    govde = cihaz_kapi_hazirla(govde)
                with _kilit:
                    sonuc = islem(govde)
        except KeyError:
            return self._yanit(400, "Eksik bilgi gönderildi. Sayfayı yenileyip tekrar deneyin.")
        except ValueError as e:
            return self._yanit(400, str(e))
        except OSError as e:                    # dosya yolu / cihaz adresi içerebilir: ayrıntı yalnız yöneticiye
            return self._yanit(400, str(e) if yonetici_mi(self._oturum) else "Cihaza ulaşılamadı. Biraz sonra tekrar deneyin.")
        except Exception:                  # noqa: BLE001  beklenmeyen hata: arayüz sessiz kalmasın, uyarı göstersin
            import traceback
            traceback.print_exc()
            return self._yanit(500, "İşlem yapılamadı. Ayrıntı sunucunun hata günlüğünde.")
        self._yanit(200, json.dumps(sonuc if isinstance(sonuc, dict) else {}, ensure_ascii=False), "application/json; charset=utf-8")

    def end_headers(self):
        self.send_header("Cache-Control", getattr(self, "_onbellek", None) or "no-store")
        self._onbellek = None
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Permissions-Policy", "camera=(), microphone=(), geolocation=(), payment=(), usb=()")
        self.send_header("Cross-Origin-Opener-Policy", "same-origin")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header("Content-Security-Policy",
                         f"default-src 'self'; script-src 'nonce-{getattr(self, '_nonce', '') or 'yok'}'; "
                         "style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; connect-src 'self'; font-src 'self'; "
                         "object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'")
        guvenli = TLS or (IIS and self._https())
        if guvenli:
            self.send_header("Strict-Transport-Security", "max-age=31536000")
        c = getattr(self, "_cerez_yaz", None)
        if c is not None:
            ek = "; Path=/; HttpOnly; SameSite=Strict" + ("; Secure" if guvenli else "")
            self.send_header("Set-Cookie", f"{CEREZ}={c}{ek}" if c else f"{CEREZ}={ek}; Max-Age=0")
            self._cerez_yaz = None
        if getattr(self, "_onbellek_sil", False):
            self.send_header("Clear-Site-Data", '"cache"')
        super().end_headers()

    def _ikili(self, b, tur):
        self.send_response(200)
        self.send_header("Content-Type", tur)
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(b)

    def _yanit(self, kod, metin, tur="text/plain; charset=utf-8"):
        b = metin.encode("utf-8")
        self.send_response(kod)
        self.send_header("Content-Type", tur)
        self.send_header("Vary", "Accept-Encoding")
        if len(b) > 2048 and "gzip" in (getattr(self, "headers", None) or {}).get("Accept-Encoding", ""):   # sayfa ~190 KB, /api/canli ~140 KB (1,5 sn'de bir)
            b = gzip.compress(b, compresslevel=5)
            self.send_header("Content-Encoding", "gzip")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(b)

    def log_message(self, *a):
        pass


class Sunucu(ThreadingHTTPServer):
    """Oturumu olmayan bağlantı OTURUMSUZ_SN içinde bitmezse kapatılır ve sayıları sınırlıdır: yarım bırakılan ya da damla
    damla gönderilen isteklerle iş parçacıkları tüketilemez. Açık oturumlar (canlı yayın) etkilenmez."""
    daemon_threads = True
    request_queue_size = 64
    OTURUMSUZ_SN, OTURUMSUZ_MAX = 15, 100

    def __init__(self, *a, **k):
        self._oturumsuz, self._os_kilit = {}, Lock()          # soket -> bağlandığı an (en eski başta)
        super().__init__(*a, **k)

    @staticmethod
    def _kes(s):
        try:
            s.shutdown(socket.SHUT_RDWR)                       # okuyan iş parçacığı uyanır, soketi kendisi kapatır
        except OSError:
            pass

    def process_request(self, request, client_address):
        with self._os_kilit:
            fazla = next(iter(self._oturumsuz)) if len(self._oturumsuz) >= self.OTURUMSUZ_MAX else None
            self._oturumsuz.pop(fazla, None)
            self._oturumsuz[request] = time.monotonic()
        if fazla is not None:
            self._kes(fazla)
        super().process_request(request, client_address)

    def tanindi(self, s):
        with self._os_kilit:
            self._oturumsuz.pop(s, None)

    def shutdown_request(self, request):
        self.tanindi(request)
        super().shutdown_request(request)

    def service_actions(self):                                 # serve_forever yaklaşık yarım saniyede bir çağırır
        sinir = time.monotonic() - self.OTURUMSUZ_SN
        with self._os_kilit:
            eski = [s for s, t in self._oturumsuz.items() if t < sinir]
            for s in eski:
                del self._oturumsuz[s]
        for s in eski:
            self._kes(s)


def tek_kopya():
    """Aynı klasörde ikinci FaceID çalışmasın (IIS + eski Bekçi görevi gibi): iki kopya aynı kapıyı iki kez açar ve
    kayıt dosyalarına birlikte yazar. Kilit süreç bitince Windows tarafından bırakılır."""
    yol = Path("data") / "calisiyor.kilit"
    yol.parent.mkdir(exist_ok=True)
    f = open(yol, "a+b")                     # noqa: SIM115  süreç boyunca açık kalmalı
    try:
        f.seek(0)
        msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
    except OSError:
        print("FaceID bu klasörde zaten çalışıyor (IIS ya da başka bir başlatma). İkinci kopya başlatılmadı.", flush=True)
        sys.exit(3)
    return f


if __name__ == "__main__":
    _KILIT = tek_kopya()
    ag_ayarlarini_dogrula()           # güvensiz ağ ayarıyla hiçbir şey başlamasın
    try:                              # .env'de açık duran şifre ve bağlantı bilgileri şifreli kayda geçsin
        _tasinan = ayarlar.env_tasi()
        if _tasinan:
            print(".env'den şifreli kayda taşındı: " + ", ".join(_tasinan), flush=True)
    except (ValueError, OSError) as _e:
        print(f"UYARI: .env'deki bilgiler şifreli kayda taşınamadı ({_e.__class__.__name__})", flush=True)
    for d in (birlestir.KOK, birlestir.KISILER.parent, canli.KLASOR):      # yeni kurulum: veri klasörleri
        d.mkdir(parents=True, exist_ok=True)
    birlestir.calistir()   # geçişleri hazırla (önbellekten hızlı)
    CANLI.baslat()
    kameralari_esitle()        # Cihazlar sayfasında eklenmiş ek kameralar
    sunucu = Sunucu((DINLE, PORT), partial(Isleyici, directory=str(VERI)))
    _eski_hata = sunucu.handle_error

    def _hata(istek, adres):                      # düz http ile https'e bağlanma, yarım kalan bağlantı: sessizce kapat
        if isinstance(sys.exc_info()[1], (ssl.SSLError, ConnectionError, TimeoutError)):
            return
        _eski_hata(istek, adres)
    sunucu.handle_error = _hata
    if TLS:
        bag = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        bag.minimum_version = ssl.TLSVersion.TLSv1_2
        bag.load_cert_chain(TLS_SERTIFIKA, TLS_ANAHTAR)
        # el sıkışma bağlantının kendi iş parçacığında yapılır (yavaş istemci diğerlerini bekletmesin)
        sunucu.socket = bag.wrap_socket(sunucu.socket, server_side=True, do_handshake_on_connect=False)
    if IIS:
        print(f"IIS altında çalışıyor: 127.0.0.1:{PORT} (site: {', '.join(ADRESLER) or 'FACEID_ADRES boş'})", flush=True)
    else:
        print(f"{SEMA}://127.0.0.1:{PORT}/" + (f"  (ağ: {', '.join(f'{SEMA}://{a}:{PORT}/' for a in ADRESLER)})" if DINLE != "127.0.0.1" else ""))
    sunucu.serve_forever()
