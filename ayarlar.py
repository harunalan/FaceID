"""Bilgisayara / kuruluma özel tüm ayarlar burada (şablon: .env.ornek).

.env'de olmayan ya da boş bırakılan ayar için aşağıdaki varsayılan kullanılır. Şifreler için varsayılan yoktur.

GUVENLI ayarlar (Luxriot, ana kamera, arama bölgesi, saklama süreleri) arayüzden yönetilir, şifreli dosyada durur
(kamera_sifre.py) ve .env'dekinin yerine geçer. .env'ye yazılmış olanlar ilk açılışta şifreli kayda taşınıp .env'den silinir
(env_tasi).
"""
import json
import re
import threading
import time
from pathlib import Path

KOK = Path(__file__).resolve().parent
ENV = KOK / ".env"

VARSAYILAN = {
    # Ana kamera arayüzden bağlanır (Cihazlar). Ayrıca .env ile: usb:0 | http://... | rtsp://... | dosya:C:/video.mp4 (kamera.py)
    "KAMERA_KAYNAK": "",
    # Kameradan doğrudan RTSP (rtsp.py)
    "RTSP_IP": "", "RTSP_PORT": "554", "RTSP_KULLANICI": "", "RTSP_SIFRE": "", "RTSP_YOL": "",
    # Luxriot kamera kayıt sunucusu (isteğe bağlı)
    "LUXRIOT_URL": "",
    "LUXRIOT_KAMERA": "",                        # ana kameranın Luxriot numarası
    # FaceID arayüzü (sadece bu bilgisayardan açılır: 127.0.0.1)
    "FACEID_PORT": "8770",
    "FACEID_CALISMA_BASLA": "00:00",
    "FACEID_CALISMA_BITIS": "23:59",
    "FACEID_CIZGI": "200,700,1720,700",          # x1,y1,x2,y2 (1920 genişlikte); arayüzden çizilirse data/canli/ayar.json önceliklidir
    "FACEID_VIDEO_GUN": "15",
    "FACEID_FOTO_GUN": "30",
    "FACEID_KAYITSIZ_SAAT": "72",                # otomatik "kayıtsız kişi" sayılan geçişin fotoğraf/videosu bu kadar saat tutulur
    "FACEID_KAYIT_GUN": "30",                    # giriş geçmişi, fotoğraf, video, günlükler en fazla bu kadar gün (1-30; saklama.py)
    # Performans
    "FACEID_MOTOR": "onnxruntime",               # onnxruntime (hızlı) | opencv; onnxruntime yoksa opencv'ye düşer
    "FACEID_IS_PARCACIGI": "otomatik",           # bir model çalıştırmasının kullandığı en çok çekirdek (otomatik: yarısı, en çok 4)
    "FACEID_IMZA_ISCI": "2",                     # aynı anda çıkarılan yüz imzası (her biri FACEID_IS_PARCACIGI kadar çekirdek)
    "FACEID_KAYNAK": "otomatik",                 # ana kamera: otomatik | canli | arsiv = Luxriot; yalniz_rtsp; rtsp = hibrit (RTSP + Luxriot yedeği)
    "FACEID_ILGI_BOLGE": "",                     # kişi aranan bölge x0,y0,x1,y1 (1920 genişlikte); boş = tüm görüntü
    # Yönetici girişi ve ağ erişimi (guvenlik.py)
    "FACEID_DINLE": "127.0.0.1",                 # 127.0.0.1 = sadece bu bilgisayar; 0.0.0.0 = ağa açık (HTTPS zorunlu)
    "FACEID_ADRES": "",                          # ağdan açılırken tarayıcıya yazılan sunucu adı/IP (virgülle birden çok)
    "FACEID_TLS_SERTIFIKA": "",                  # HTTPS sertifikası (PEM) yolu
    "FACEID_TLS_ANAHTAR": "",                    # HTTPS özel anahtarı (PEM) yolu
    "FACEID_OTURUM_SAAT": "12",                  # giriş en çok bu kadar saat geçerli
    "FACEID_BOSTA_DAKIKA": "30",                 # bu kadar dakika hiç istek gelmezse (sayfa kapalı) oturum kapanır
    # Yüz şablonu havuzu (sablon.py): kişi başına çapa + güncel örnek, aylık kademeli yenileme
    "SABLON_CAPA": "20",                         # onaylı, otomatik silinmeyen örnek sayısı
    "SABLON_GUNCEL": "40",                       # kesin tanınan geçişlerden güncel örnek sayısı
    "SABLON_YENILEME_ADET": "10",                # her kişinin aylık sırasında değişen güncel örnek sayısı
    "SABLON_MIN_GUVEN": "99",                    # otomatik örnek için en az güven (%); kapı eşiğinden ayrı
    "SABLON_KARANTINA_SAAT": "24",               # otomatik örnek kullanılmadan önce bekler (yanlışsa düşer)
    # Kapı (kapi.py, kapi_http.py)
    "KAPI_ADI": "Ana kapı",                      # arayüzde görünen ad
    "KAPI_SISTEMI": "yok",                       # yok = kapı bağlı değil, yalnız kayıt | http = KAPI_HTTP_URL'ye istek
    "KAPI_HTTP_URL": "",
    "KAPI_HTTP_YONTEM": "GET",
    "KAPI_HTTP_BASLIK": "",
    "KAPI_HTTP_GOVDE": "",
    "KAPI_BEKLEME_SN": "5",
    "KAPI_MIN_GUVEN": "90",
    "KAPI_ESKI_KARE_SN": "2",                    # görüntü bundan daha geride kaldıysa kapı otomatik açılmaz
}

# Arayüzden kaydedilince şifreli saklanan ayarlar (.env'deki karşılıkları boşaltılır)
GUVENLI = ("LUXRIOT_URL", "LUXRIOT_USER", "LUXRIOT_PASS", "RTSP_IP", "RTSP_PORT", "RTSP_KULLANICI", "RTSP_SIFRE", "RTSP_YOL",
           "LUXRIOT_KAMERA", "FACEID_KAYNAK", "KAMERA_KAYNAK",
           "FACEID_ILGI_BOLGE", "FACEID_VIDEO_GUN", "FACEID_FOTO_GUN", "FACEID_KAYITSIZ_SAAT")
_kayit_kilit = threading.RLock()
_onbellek = None
_duz = set()                                     # GUVENLI olup hâlâ .env'de düz metin duranlar
GUVENLI_SORUN = {"metin": None}                  # şifreli kayıt okunamadıysa nedeni (arayüzde gösterilir)


def _env_ham():
    """.env'de yazan değerler (varsayılanlar ve şifreli kayıt olmadan)."""
    d = {}
    if ENV.exists():
        for s in ENV.read_text(encoding="utf-8").splitlines():
            if "=" in s and not s.strip().startswith("#"):
                k, v = s.split("=", 1)
                d[k.strip()] = v.strip().strip('"').strip("'")
    return d


def env_tasi():
    """.env'de düz metin duran GUVENLI ayarları şifreli kayda taşır (galeri.py açılırken). Şifreli kayıtta zaten varsa kayıttaki
    geçerli kalır. Kayıt çözülemiyorsa ValueError; .env'ye dokunulmaz. Döner: taşınan ayar adları."""
    import kamera_sifre
    with _kayit_kilit:
        ham = _env_ham()
        d = kamera_sifre.al("sistem") or {}
        yeni = {k: ham[k] if k == "KAMERA_KAYNAK" else d.get(k, ham[k]) for k in GUVENLI if ham.get(k)}
        if yeni:
            guvenli_kaydet(yeni)
        return sorted(yeni)


def env():
    """.env içeriği (+ varsayılanlar). Her çağrıda dosyayı yeniden okumaz; yeniden okumak için yenile()."""
    global _onbellek
    if _onbellek is None:
        d = dict(VARSAYILAN)
        ham = _env_ham()
        d.update({k: v for k, v in ham.items() if v != "" or k not in VARSAYILAN})
        _duz.clear()
        _duz.update(k for k in GUVENLI if ENV.exists() and d.get(k) and d[k] != VARSAYILAN.get(k))
        try:
            import kamera_sifre
            d.update({k: v for k, v in (kamera_sifre.al("sistem") or {}).items() if k in GUVENLI})
            GUVENLI_SORUN["metin"] = None
        except (ValueError, OSError) as e:
            GUVENLI_SORUN["metin"] = str(e)
        if ham.get("KAMERA_KAYNAK"):              # .env'ye yeni yazılan kamera, kayıttakinin yerine geçer
            d["KAMERA_KAYNAK"] = ham["KAMERA_KAYNAK"]
        m = re.fullmatch(r"luxriot:(\d{1,9})", d["KAMERA_KAYNAK"].strip())
        if m:                                     # luxriot:12 = Luxriot'taki 12 numaralı kamera
            d.update(KAMERA_KAYNAK="", LUXRIOT_KAMERA=m[1])
            if d["FACEID_KAYNAK"] in ("rtsp", "yalniz_rtsp"):
                d["FACEID_KAYNAK"] = "otomatik"
        _onbellek = d
    return _onbellek


def yenile():
    global _onbellek
    _onbellek = None
    return env()


def duz_metin(ad):
    """Bu ayar .env'de düz metin mi duruyor?"""
    env()
    return ad in _duz


def guvenli_kaydet(yeni):
    """Bağlantı ayarlarını şifreli kaydeder, sonra .env'deki düz metin karşılıklarını boşaltır (kayıt geri okunup
    doğrulanmadan .env'ye dokunulmaz)."""
    if set(yeni) - set(GUVENLI):
        raise ValueError("Bilinmeyen ayar.")
    with _kayit_kilit:
        _guvenli_kaydet(yeni)


def guvenli_sil(adlar):
    """Kayıtlı bağlantı bilgisini şifreli kayıttan (ve kaldıysa .env'den) siler."""
    if set(adlar) - set(GUVENLI):
        raise ValueError("Bilinmeyen ayar.")
    with _kayit_kilit:
        _guvenli_kaydet({}, adlar)


def _guvenli_kaydet(yeni, sil=()):
    import kamera_sifre
    try:
        d = kamera_sifre.al("sistem") or {}
    except ValueError:                           # başka bilgisayardan gelmiş kayıt: yenisi yazılır
        d = {}
    d.update({k: str(v) for k, v in yeni.items()})
    for k in sil:
        d.pop(k, None)
    kamera_sifre.kaydet("sistem", d)
    if ENV.exists():
        eski = ENV.read_bytes().decode("utf-8")
        metin = re.sub(r"(?m)^([ \t]*(?:" + "|".join([*yeni, *sil]) + r")[ \t]*=)[^\r\n]*", r"\1", eski)
        if metin != eski:
            g = ENV.with_name(".env.yeni")
            g.write_bytes(metin.encode("utf-8"))
            g.replace(ENV)
    yenile()


def json_oku(yol):
    """Ayar dosyasını okur. Döner: (içerik, sorun). Dosya yoksa ({}, None): kurulumda henüz oluşmamıştır.
    Dosya var ama okunamıyorsa ({}, "neden"): kapı kararı veren yerler bunu "izin yok" sayar."""
    sorun = None
    for i in range(3):                               # başka bir program dosyayı o an tutuyor olabilir
        if i:
            time.sleep(0.05)
        try:
            d = json.loads(Path(yol).read_text(encoding="utf-8"))
            return (d, None) if isinstance(d, dict) else ({}, "içeriği beklenen biçimde değil")
        except FileNotFoundError:
            return {}, None
        except ValueError:                           # bozuk JSON ya da bozuk karakter
            sorun = "içeriği bozuk"
        except OSError as e:
            sorun = f"açılamadı ({e.__class__.__name__})"
    return {}, sorun


def al(ad, zorunlu=False):
    v = env().get(ad, "")
    if zorunlu and not v:
        raise ValueError(f".env dosyasında {ad} eksik")
    return v


def tamsayi(ad):
    v = al(ad)
    if not re.fullmatch(r"\d+", v or ""):
        raise ValueError(f".env: {ad} bir sayı olmalı (şu an: {v!r})")
    return int(v)


def ondalik(ad):
    try:
        return float(al(ad))
    except ValueError:
        raise ValueError(f".env: {ad} bir sayı olmalı (şu an: {al(ad)!r})") from None


def saat(ad):
    v = al(ad)
    if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", v or ""):
        raise ValueError(f".env: {ad} SS:DD biçiminde olmalı (şu an: {v!r})")
    return v


def cizgi():
    p = [int(x) for x in al("FACEID_CIZGI").replace(" ", "").split(",")]
    if len(p) != 4:
        raise ValueError(".env: FACEID_CIZGI x1,y1,x2,y2 biçiminde olmalı")
    return [[p[0], p[1]], [p[2], p[3]]]
