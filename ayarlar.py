"""Bilgisayara / kuruluma özel tüm ayarlar burada, hepsi .env dosyasından okunur (şablon: .env.ornek).

.env'de olmayan ya da boş bırakılan ayar için aşağıdaki varsayılan kullanılır. Şifreler için varsayılan yoktur.
"""
import json
import re
import time
from pathlib import Path

KOK = Path(__file__).resolve().parent
ENV = KOK / ".env"

VARSAYILAN = {
    # Kamera (kamera.py): rtsp://... | http://... | usb:0 | luxriot:12 | dosya:C:/video.mp4
    "KAMERA_KAYNAK": "",
    "LUXRIOT_URL": "",                           # yalnız kaynak luxriot:<no> ise
    "LUXRIOT_USER": "",
    "LUXRIOT_PASS": "",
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
    "FACEID_KAYNAK": "otomatik",                 # yalnız Luxriot: otomatik | canli | arsiv (okuyucu.py)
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

_onbellek = None


def env():
    """.env içeriği (+ varsayılanlar). Her çağrıda dosyayı yeniden okumaz; yeniden okumak için yenile()."""
    global _onbellek
    if _onbellek is None:
        d = dict(VARSAYILAN)
        if ENV.exists():
            for s in ENV.read_text(encoding="utf-8").splitlines():
                if "=" in s and not s.strip().startswith("#"):
                    k, v = s.split("=", 1)
                    v = v.strip().strip('"').strip("'")
                    if v != "" or k.strip() not in VARSAYILAN:
                        d[k.strip()] = v
        _onbellek = d
    return _onbellek


def yenile():
    global _onbellek
    _onbellek = None
    return env()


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
