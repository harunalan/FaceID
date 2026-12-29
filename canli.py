"""Canlı izleme: kamera yayını -> kişi takibi -> çizgi geçişi -> yüz tanıma.

- Kaynak: IP kamera (rtsp.py), Luxriot (arsiv.py) ya da .env KAMERA_KAYNAK (kamera.py: USB, MJPEG, video dosyası).
- Okuyucu AYRI İŞLEMDE (okuyucu.py) en yeni kareyi paylaşılan belleğe yazar. İşleyici boştaki ilk anında en yeni
  kareyi işler. Model çalıştırma: motor.py (onnxruntime).
- Kişiler YOLOX ile bulunur, basit IoU takibiyle izlenir; ayak noktası çizgiyi geçince "geçiş" olayı açılır.
- Yüz: kişinin baş bölgesi büyütülüp YuNet ile aranır, arşivdekiyle aynı 224'lük hizayla AuraFace imzası çıkarılır.
- Tanıma: izin imzaları, işaretli geçişlerin imzalarıyla karşılaştırılır (birlestir.gecis_benzerlik ile aynı ölçü);
  en iyi kişi ESIKLER["tanima"] üstündeyse o kişi, değilse "tanınmadı".
- Olaylar data/canli/olaylar.json'a, olay yüzü data/canli/yuz/<id>.jpg'ye yazılır (sadece bu bilgisayarda).
  Kullanıcı her olayı Doğru / Yanlış işaretler; tanınmayan + "doğru" (gerçekten kayıtsız kişi) olayların yüzü silinir.
"""
import json
import os
import shutil
import threading
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

import cv2
import numpy as np

import birlestir
import ayarlar
import cihazlar
import rtsp
import kapi
import motor
import okuyucu
import takvim
import sablon
import onarim
import saklama

cv2.setNumThreads(4)     # tüm çekirdeklere yaymak işlemciyi boşa yakar

KLASOR = Path("data/canli")
OLAYLAR = KLASOR / "olaylar.json"
AYAR = KLASOR / "ayar.json"
YUNET = "models/face_detection_yunet_2023mar.onnx"
YOLOX = "models/object_detection_yolox_2022nov.onnx"
VARSAYILAN_CIZGI = ayarlar.cizgi()   # .env: FACEID_CIZGI (1920 genişlikte)
IMZA_ISCI = max(1, min(4, ayarlar.tamsayi("FACEID_IMZA_ISCI")))   # aynı anda çıkarılan yüz imzası (ayrı iş parçacıkları)


def _ilgi_bolge():
    v = ayarlar.al("FACEID_ILGI_BOLGE").replace(" ", "")
    if not v:
        return None
    p = [int(x) for x in v.split(",")]
    if len(p) != 4 or not (0 <= p[0] < p[2] and 0 <= p[1] < p[3]):
        raise ValueError("FACEID_ILGI_BOLGE x0,y0,x1,y1 biçiminde olmalı (x0<x1, y0<y1)")
    return p


def ayar_yenile():
    """Arayüzden değişen arama bölgesi ve saklama süreleri yeniden başlatmadan geçerli olur."""
    global ILGI_BOLGE, KLIP_GUN, FOTO_GUN, KAYITSIZ_SAAT
    ILGI_BOLGE = _ilgi_bolge()
    KLIP_GUN, FOTO_GUN, KAYITSIZ_SAAT = (ayarlar.tamsayi(a) for a in ("FACEID_VIDEO_GUN", "FACEID_FOTO_GUN", "FACEID_KAYITSIZ_SAAT"))


ILGI_BOLGE = _ilgi_bolge()        # sadece ANA kamerada; kişi bu bölgede aranır (YOLOX girişi büyür, boş duvar atlanır)
KISI_ESIK = 0.40
KISI_DUSUK = 0.15        # ByteTrack yaklaşımı: bu..KISI_ESIK arası tespitler YENİ iz açmaz, sadece süren izi taşır (örtüşme)
PESINDEN_SN = 8.0        # kapı açıldıktan sonra bu süre içinde, kapıyı kendisi açamayan biri geçerse "peşinden geçiş"
KISI_NMS = 0.60          # yan yana / arka arkaya yürüyen iki kişi tek kutuda birleşmesin
YUZ_ESIK = 0.6
# Yüz kalite kapısı: kafanın arkası/tepesi "yüz" sanılabilir. Hizalanmış 224'lük yüzde
# yüz yeniden aranır; gerçek yüzde bulunur ve gözler/burun/ağız şablona oturur. İyi karelerin çoğu
# geçer, hatalı yüzlerin çoğu elenir.
YUZ_KABUL = 0.70         # ilk tespitte en az bu skor
TEKRAR_SKOR = 0.72       # hizalı yüzde yeniden tespit skoru
TEKRAR_SAPMA = 34.0      # yeniden bulunan noktaların şablondan ortalama sapması (px, 224'lük)
CANLI_MIN_GEN = 28       # yüz genişliği (px)
IZ_KOPMA_SN = 1.5        # bu kadar görülmeyen iz biter
TAHMIN_ESIK = 1.25       # kare seyrekleşince: kişinin hızına göre tahmin edilen yere bu kadar (kutu boyu) yakın tespit aynı kişi
SIFRE_RED = "kamera şifresi kabul edilmedi"
KAMERA_YOK = "kamera bağlanmadı"
AKIS_DONMA_SN = 5.0      # bu kadar yeni kare gelmezse yayın donmuş sayılır, yeniden bağlanılır
OLAY_KAPANIS_SN = 4.0    # geçişten sonra en fazla bu kadar daha yüz toplanır
# Gölge kapı kuralı: 0.53 üstü güvenilir, 0.46-0.53 arası belirsizdir. Kural: skor >= YUKSEK ise açar; GRI..YUKSEK arasında ancak ikinci adaydan
# FARK kadar önde ve en az YUZ yüz görülmüşse. Her olaya "golge" yazılır.
GOLGE_YUKSEK = 0.53
GOLGE_GRI = 0.46
GOLGE_FARK = 0.10
GOLGE_YUZ = 3
# Kural kapıda uygulanır (yanlış açılışların çoğunu engeller,
# doğru kişilerin küçük bir bölümünde kapı otomatik açılmaz). %90 güven eşiği (kapi.MIN_GUVEN) de geçerli kalır. False: kapıda uygulanmaz.
GOLGE_KAPIDA = True
MIN_GEN = birlestir.MIN_GEN
MAX_IMZA = 12            # iz başına EN İYİ bu kadar yüz tutulur
GOSTER_GEN = 960         # arayüze gönderilen görüntü genişliği
TAMPON_SN = 20           # geçiş kaydı için bellekte tutulan son kareler
KLIP_ONCE_MAX = 12       # kayıt, kişinin ilk görüldüğü andan başlar ama geçişten en fazla bu kadar önce
KAYITSIZ = "__kayitsiz"
YUZSUZ = "__yuzsuz"       # kişinin yüzü hiç görünmedi (arkası dönük, başı eğik): doğru/yanlış sayılmaz
KOTU = "__kotu"           # görüntü tanınamayacak kadar kötü: doğru/yanlış sayılmaz, tanımaya girmez
CIKAN_BAS_PAY = 0.12             # izi çizginin boyunun bu kadarından daha içeride başlayan kişi "çıkan" sayılır; yüzü taranmaz
CIKAN_DONUS_PAY = 0.25           # çıkan kişi geri dönerse, çizgiyi boyunun bu kadarı geçince giriş sayılır (çizgide duraksama giriş değildir)
CIZGI_PAY = 0.12         # çizgi uçlarından bu oran kadar taşan geçişler de sayılır
# Çalışma günleri/saatleri: takvim.py (data/takvim.json, arayüzden ayarlanır; yoksa .env FACEID_CALISMA_*). Dışında kamera kapalı.
BOS_ARALIK_SN = 0.5      # kimse yokken ve hareket yokken görüntü bu aralıkla yenilenir (kişi tespiti yapılmaz)
SEYREK_SONRA_SN = 5.0    # hareket var ama bu süredir kişi bulunmuyorsa (ağaç, ekran, ışık) kişi tespiti seyrekleşir ...
SEYREK_ARALIK_SN = 0.25  # ... bu aralıkla yapılır; kişi görülünce hemen her kareye döner (tek kamera 3 çekirdek harcıyordu)
HAREKET_ORAN = 0.002     # küçültülmüş karede değişen piksel oranı bunun üstündeyse hareket var
# Saklama: her saat kontrol edilir, süresi dolan kendiliğinden silinir.
KLIP_GUN = ayarlar.tamsayi("FACEID_VIDEO_GUN")   # kısa geçiş videoları (.env)
FOTO_GUN = ayarlar.tamsayi("FACEID_FOTO_GUN")    # giriş kaydının yüz fotoğrafı (.env)
KAYITSIZ_SAAT = ayarlar.tamsayi("FACEID_KAYITSIZ_SAAT")   # otomatik kayıtsız: düzeltme payı, sonra yüz verisi silinir (.env) (kayıt satırı kalır: kim, ne zaman, sonuç)
#                          tanımada kullanılan (şablon havuzundaki) yüz imzaları (resim değil) silinmez;
#                          diğer imzalar KAYITSIZ_SAAT (en az 48 sa) sonra silinir.

SABLON = np.array([[38.2946, 51.6963], [73.5318, 51.5014], [56.0252, 71.7366],
                   [41.5493, 92.3655], [70.7299, 92.2041]], np.float32) * 2   # 224 hizası (arşiv günleriyle aynı)


# Skor -> "% emin" (işaretli geçişler + kayıtsız-kişi benzetimi üzerinde lojistik uyum;
# 0.43 -> ~%55, 0.45 -> ~%80, 0.50 ve üstü -> ~%99.)
GUVEN_A, GUVEN_B = 65.87, -28.13


ETIKET_MIN_GUVEN = 70            # canlı görüntüde kişinin üstüne isim yazmak için en düşük ihtimal (%); kapı ve kayıt kuralını etkilemez


def _ascii(m):
    """cv2.putText Türkçe harf yazamaz."""
    return m.translate(str.maketrans("çğıöşüÇĞİÖŞÜ–", "cgiosuCGIOSU-"))


def guven(skor):
    """Bu skorla en yakın kişinin gerçekten o kişi olma olasılığı (%), 0-99."""
    if not skor:
        return 0
    return int(min(99, max(0, round(100 / (1 + np.exp(-(GUVEN_A * float(skor) + GUVEN_B)))))))


def seviye(skor):
    """Arayüzde gösterilen tanıma gücü. Yüzde yanıltıcı olabilir: 0.46-0.53 arası %90-99 görünür ama güvenilir
    değildir. Sınırlar kapı kuralıyla (GOLGE_*) aynı; kapı kararı değişmez."""
    return "guclu" if (skor or 0) >= GOLGE_YUKSEK else "belirsiz" if (skor or 0) >= GOLGE_GRI else "zayif"


def seviye_gecis(isim, skor, ikinci, yuz, golge=None):
    """Geçişin gösterilen gücü: belirsiz bölgede kapı kuralı (fark + yüz sayısı) tuttuysa "iyi", tutmadıysa
    "belirsiz". golge: kuralın geçiş anındaki sonucu; son değerler sonradan değişse de yazı kapı kararıyla aynı kalır."""
    s = seviye(skor)
    if s != "belirsiz" or not isim:
        return s
    tuttu = golge.get("acar") and golge.get("isim") == isim if golge else Canli._golge_kural(skor, ikinci, yuz)[0]
    return "iyi" if tuttu else s


def _ayar_oku():
    """data/canli/ayar.json, değiştirmek için. Okunamıyorsa üzerine yazılmaz (çizgi ve ana anahtar kaybolmasın)."""
    a, sorun = ayarlar.json_oku(AYAR)
    if sorun:
        raise ValueError(f"{AYAR.as_posix()} okunamıyor: {sorun}. Dosya düzeltilmeden değişiklik yapılamaz.")
    return a


def _yaz(yol, d):
    yol.parent.mkdir(parents=True, exist_ok=True)
    t = yol.with_suffix(".tmp")
    t.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
    t.replace(yol)


def _taraf(p, a, b):
    return (b[0] - a[0]) * (p[1] - a[1]) - (b[1] - a[1]) * (p[0] - a[0])


def _kesisir(p1, p2, a, b):
    """p1->p2 hareketi a-b doğru parçasını kesiyor mu?"""
    d1, d2 = _taraf(p1, a, b), _taraf(p2, a, b)
    d3, d4 = _taraf(a, p1, p2), _taraf(b, p1, p2)
    return d1 * d2 < 0 and d3 * d4 < 0


def _iou(a, b):
    iw = max(0, min(a[2], b[2]) - max(a[0], b[0]))
    ih = max(0, min(a[3], b[3]) - max(a[1], b[1]))
    i = iw * ih
    return i / ((a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - i + 1e-9)


# ------------------------------------------------------------ çoklu kamera
# Her kamera için bir Canli örneği çalışır (galeri.py yönetir). Olay listesi, olay klasörleri (yuz/imza/klip),
# tanıma galerisi ve ana anahtar TÜM kameralarda ortaktır. Otomatik kapı tetiği SADECE ana kamerada vardır
# (ana kamera -> ana kapı); ek kamera yalnız bağlı olduğu "otomatik" kapıyı açar.
_ORTAK_KILIT = threading.Lock()
_ORTAK = {"olaylar": None}
_SISTEM = {"acik": True}          # ana anahtar (data/canli/ayar.json -> sistem_acik)
_GALERI = {"g": [], "t": 0.0, "kuruluyor": False}
_GALERI_KILIT = threading.Lock()
_ORNEKLER = []                    # çalışan Canli örnekleri (ana anahtar değişince hepsi uyansın)
TARAF_NOKTA = {"alt": (0.5, 1.0), "ust": (0.5, 0.0), "sol": (0.0, 0.5), "sag": (1.0, 0.5)}   # kameranın olduğu kenar


def galeri_sifirla():
    """Yeni işaret/örnek: tanıma galerisi bir sonraki karede yenilensin (tüm kameralar)."""
    _GALERI["t"] = 0.0


def _onizleme(kare):
    o = GOSTER_GEN / kare.shape[1]
    kare = cv2.resize(kare, None, fx=o, fy=o, interpolation=cv2.INTER_AREA)
    return cv2.imencode(".jpg", kare, [cv2.IMWRITE_JPEG_QUALITY, 82])[1].tobytes(), kare.shape[1], kare.shape[0]


def tek_kare_rtsp(ayar):
    """"Görüntüyü dene", RTSP kamera: (jpeg, genişlik, yükseklik, bulunan yayın adresi)."""
    kare, yol = rtsp.tek_kare(cv2, ayar)
    return (*_onizleme(kare), yol)


def tek_kare(luxriot, zaman_asimi=15):
    """Cihazlar sayfasındaki "Görüntüyü dene": Luxriot'tan o kameranın tek canlı karesi (JPEG, 960 genişlik)."""
    if not str(luxriot).isdigit():
        raise ValueError("Luxriot kamera numarası bir sayı olmalı.")
    arsiv = Arsiv(kamera=luxriot)
    tok = str(uuid.uuid4())
    arsiv._acici().open(f"{arsiv.url}/live/{int(luxriot)}/addStreamToken?stream=mainStream&token={tok}", timeout=zaman_asimi).read()
    cap = cv2.VideoCapture(f"{arsiv.url}/retrieveLiveStreamByToken?token={tok}", cv2.CAP_FFMPEG,
                           [cv2.CAP_PROP_OPEN_TIMEOUT_MSEC, zaman_asimi * 1000, cv2.CAP_PROP_READ_TIMEOUT_MSEC, zaman_asimi * 1000])
    try:
        ok, kare = cap.read()
    finally:
        cap.release()
    if not ok:
        raise ConnectionError(f"{luxriot} numaralı kameradan görüntü alınamadı")
    return _onizleme(kare)


class Canli:
    def __init__(self, kamera=None):
        """kamera: cihazlar.py kaydı; None = ana kamera (otomatik kapı tetiği bunda)."""
        kam = kamera or cihazlar.ana_kamera()
        self.kid = kam["id"]
        self.ana = self.kid == cihazlar.ANA
        self.luxriot = str(kam["luxriot"])
        self.kaynak = kam.get("kaynak") or "luxriot"   # rtsp | luxriot | hibrit (Cihazlar sayfası)
        self.rtsp = kam.get("rtsp")              # ek kameranın RTSP kaydının sürümü (değişince yeniden bağlanılır)
        self._yeniden = False                    # bağlantı ayarı değişti: okuyucu işlemi yeni ayarla başlatılsın
        self._sifre_red = False                  # kamera RTSP şifresini reddetti: ayar değişene kadar yeniden denenmez
        self.ad = kam["ad"]
        self.taraf = kam.get("taraf") if kam.get("taraf") in TARAF_NOKTA else "alt"
        self.etkin = kam.get("etkin", True)
        self.calisma = cihazlar.calisma(kam)     # izle | tani | kapi (kamera sayfasındaki çalışma ayarı)
        self.bagli_kapi = kam.get("kapi")
        self.otomatik_kapi = None                # otomatik açılacak kapının id'si (yoksa None): bkz. kapi_esitle
        self.kapi_esitle()
        self.boyut = (1920, 1080)                # kareler her zaman 1920 genişliğe getirilir; yükseklik kameraya göre
        KLASOR.mkdir(parents=True, exist_ok=True)
        (KLASOR / "yuz").mkdir(exist_ok=True)
        (KLASOR / "imza").mkdir(exist_ok=True)
        if self.ana:
            ayar, sorun = ayarlar.json_oku(AYAR)
            self.cizgi, self.yon = ayar.get("cizgi", VARSAYILAN_CIZGI), ayar.get("yon")
            _SISTEM["acik"] = not sorun and ayar.get("sistem_acik", True)     # dosya okunamıyorsa kapalı başlar. Ana anahtar (arayüzün en üstü): kapalıyken takip/yüz/kapı yok
        else:
            self.cizgi, self.yon = kam.get("cizgi") or VARSAYILAN_CIZGI, kam.get("yon")
        self._uyan = threading.Event()
        with _ORTAK_KILIT:
            if _ORTAK["olaylar"] is None:
                olaylar = json.loads(OLAYLAR.read_text(encoding="utf-8")) if OLAYLAR.exists() else []
                degisti = False
                for o in olaylar:                       # bekleyen eski olaylar: otomatik işaretle
                    if not o.get("kontrol") and o.get("yon") == "geliyor":
                        if o.get("yuz_sayisi", 0) == 0:
                            o.update(kontrol="yuzsuz", gercek=None, otomatik=True)
                            degisti = True
                        elif not self._kesin(o):
                            o.update(kontrol="kayitsiz", gercek=None, otomatik=True)
                            degisti = True
                if degisti:
                    _yaz(OLAYLAR, olaylar)
                _ORTAK["olaylar"] = olaylar
        self.olaylar = _ORTAK["olaylar"]           # tüm kameralarda aynı liste, aynı kilit
        self.kilit = _ORTAK_KILIT
        self.kare_kosul = threading.Condition()
        self.son_kare, self.son_kare_t = None, 0.0
        self.goruntu, self.goruntu_no = None, 0       # arayüze giden işaretli JPEG
        self.goruntu_kosul = threading.Condition()
        self._kucuk = (None, None)                    # (goruntu_no, küçük JPEG): çoklu kamera ızgarası
        self.izler, self.sonraki_iz = [], 0
        self.durum = {"baglanti": "başlıyor", "fps": 0.0, "gecikme": 0.0, "kisi": 0}
        self._galeri = []
        self.tampon = deque()          # (t, ham JPEG 960, {iz id: kutu 960 ölçeğinde})
        self._temizlik_t = 0.0
        self._arka, self._son_hareket, self._son_bos = None, 0.0, 0.0
        # Akış gerisi ölçümü: okuyucu 25 fps'e yetişmezse kareler
        # kamera/ffmpeg tarafında birikir ve son_kare_t (okunma anı) bunu göremez. Bağlantı başına:
        # (duvar saati - akış zamanı) - o bağlantıdaki en küçük değer = canlı uçtan geride kalınan süre.
        self._akis = {"bas": None, "en_az": None, "geri": 0.0, "geri_max": 0.0, "okunan": 0}
        self._dusuk = []                 # bu karenin düşük güvenli kişi kutuları (_kisiler -> _takip)
        self._bekleyen = []              # çıkarılmakta olan yüz imzaları (_modeller'de kurulur)
        self._son_acilis = None          # (geçiş anı, isim): bu kameradan son otomatik kapı açılışı (peşinden geçiş için)
        self._eski_bas = None            # görüntü ne zamandır kapi.ESKI_KARE_SN'den geride (time.time()), değilse None
        self._istat_sifirla()
        self.durum["mod"] = "başlıyor"
        self._calis = False

    # ------------------------------------------------------------ dış arayüz
    @property
    def acik(self):
        return _SISTEM["acik"] and self.etkin

    def baslat(self):
        if self._calis:
            return
        self._calis = True
        if self not in _ORNEKLER:
            _ORNEKLER.append(self)
        threading.Thread(target=self._oku, daemon=True, name=f"canli-oku-{self.kid}").start()
        threading.Thread(target=self._isle, daemon=True, name=f"canli-isle-{self.kid}").start()
        if self.ana:                     # saklama süresi / şablon bakımı tek yerden (ortak veri)
            threading.Thread(target=self._temizlik_dongusu, daemon=True, name="canli-temizlik").start()

    def baglanti_yenile(self, kaynak=None):
        """Bağlantı ayarı arayüzden değişti: servis yeniden başlamadan yeni ayarla bağlan."""
        self.kaynak = kaynak or self.kaynak
        self._sifre_red = False
        self._yeniden = True
        self._uyan.set()

    def durdur(self):
        """Kamera Cihazlar sayfasından kaldırıldı / kapatıldı: okuma ve işleme iş parçacıkları kendiliğinden biter."""
        self._calis = False
        self._uyan.set()
        with self.kare_kosul:
            self.kare_kosul.notify_all()
        if self in _ORNEKLER:
            _ORNEKLER.remove(self)

    def olay_kamerasi(self, dosya):
        """Geçiş dosyasının ("canli/yuz/x.jpg", "canli/klip/x") ait olduğu kamera; bilinmiyorsa None (standart kullanıcı göremez)."""
        with self.kilit:
            o = next((o for o in self.olaylar if dosya in (o.get("resim"), o.get("klip"))), None)
        return (o.get("kamera") or cihazlar.ANA) if o else None

    def kucuk_kare(self, gen=480):
        """Izgara görünümü için küçültülmüş son kare. Aynı kare tüm izleyicilere bir kez hazırlanır."""
        with self.goruntu_kosul:
            jpg, no = self.goruntu, self.goruntu_no
        if jpg is None:
            return None
        if self._kucuk[0] != no:
            g = cv2.imdecode(np.frombuffer(jpg, np.uint8), cv2.IMREAD_REDUCED_COLOR_2)
            g = cv2.resize(g, (gen, max(1, round(g.shape[0] * gen / g.shape[1]))), interpolation=cv2.INTER_AREA)
            self._kucuk = (no, cv2.imencode(".jpg", g, [cv2.IMWRITE_JPEG_QUALITY, 72])[1].tobytes())
        return self._kucuk[1]

    def ozet(self, tek=False):
        """tek=True: yalnız bu kameranın geçişleri ve sayaçları; False: tüm kameralar (kişi / geçiş sayfaları)."""
        bugun = datetime.now().strftime("%Y-%m-%d")
        with self.kilit:
            gelen = [o for o in self.olaylar if o["yon"] == "geliyor"    # eski "uzaklaşan" kayıtları gösterilmez
                     and (not tek or (o.get("kamera") or cihazlar.ANA) == self.kid)]
            olaylar = [self._gosterim(o) for o in gelen[-300:]]
            b = [o for o in gelen if o["tarih"] == bugun]
        ek_kapilar = [{"id": k["id"], "ad": k["ad"], "etkin": k["etkin"], "mod": k.get("mod", "elle")} for k in cihazlar.oku()["kapilar"]]
        kameralar = [{"id": c.kid, "ad": c.ad, "ana": c.ana, "baglanti": c.durum.get("baglanti"), "kapi": c.bagli_kapi}
                     for c in sorted(_ORNEKLER, key=lambda c: (not c.ana, c.ad.casefold()))]
        return {"tek": tek, "durum": self.durum, "cizgi": self.cizgi, "yon": [round(v) for v in self._kamera_noktasi()], "calisma": takvim.bugun_metin(), "sonraki_acilis": takvim.sonraki_acilis(),
                "kamera": {"id": self.kid, "ad": self.ad, "ana": self.ana, "luxriot": self.luxriot, "taraf": self.taraf,
                           "boyut": list(self.boyut), "kapi": self.bagli_kapi, "calisma": self.calisma, "otomatik_kapi": self.otomatik_kapi},
                "kameralar": kameralar,
                "kapi": {"ad": kapi.KAPI, "mod": kapi.ayar()["mod"], "bekleme_sn": kapi.BEKLEME_SN, "min_guven": kapi.MIN_GUVEN, "seviye": [GOLGE_GRI, GOLGE_YUKSEK], "bekleme_aralik": kapi.BEKLEME_ARALIK, "guven_aralik": kapi.GUVEN_ARALIK, "kapi_hazir": kapi.acilabilir(),
                         "ek": ek_kapilar, "kayitlar": kapi.son_kayitlar(12)}, "olaylar": olaylar[::-1],
                "sayac": {"toplam": len(b), "tanindi": sum(self._kesin(o) for o in b),
                          "taninmadi": sum(not self._kesin(o) and o["yuz_sayisi"] > 0 for o in b),
                          "yuzsuz": sum(o["yuz_sayisi"] == 0 for o in b)}}

    def kisi_olaylari(self):
        """Kişi başına kullanıcının onayladığı TÜM canlı geçişler (yeniden eskiye, arayüz biçiminde).
        ozet() sadece son 300 geçişi verir; kişi sayısı ve listesi için tüm geçişler gerekir.
        gercek = onaylanan kişi; tanınmayan geçiş sonradan işaretlenince kontrol "yanlis" olur, o da kişinin geçişidir."""
        with self.kilit:
            secilen = [o for o in self.olaylar if o.get("yon") == "geliyor" and o.get("gercek")
                       and o.get("kontrol") in ("dogru", "yanlis")]
            sonuc = {}
            for o in sorted(secilen, key=lambda o: -o.get("t", 0)):
                sonuc.setdefault(o["gercek"], []).append(self._gosterim(o))
        return sonuc

    @staticmethod
    def _kesin(o):
        """Gösterimde "tanındı" sayılır mı: isim var ve güven kapı eşiğinde (KAPI_MIN_GUVEN, %90) ya da üstünde."""
        return bool(o.get("isim")) and guven(o.get("skor")) >= kapi.MIN_GUVEN

    def _gosterim(self, o):
        """Arayüze giden olay. Eşiğin altındaki tahmin "tanındı" gibi gösterilmez: isim boş, en yakın kişi + % ayrıca.
        Kayıttaki veri (olaylar.json) değişmez; doğru/yanlış hesabı ve öğrenme eskisi gibi çalışır."""
        d = dict(o, guven=guven(o.get("skor")), seviye=seviye_gecis(
            o.get("isim"), o.get("skor"), o.get("ikinci_skor"), o.get("yuz_sayisi") or 0, o.get("golge")))
        d.setdefault("kamera", cihazlar.ANA)
        if d.get("kontrol") == "dogru" and d.get("isim") and not d.get("gercek"):
            d["gercek"] = d["isim"]                  # eski biçim: "doğru" onayı kişiyi ayrıca yazmıyordu
        if d.get("isim") and not self._kesin(o):
            d["en_yakin"], d["isim"], d["dusuk_guven"] = d["isim"], None, True
        return d

    def cizgi_ayarla(self, cizgi, yon):
        """Geçiş çizgisi + giriş yönü (çizginin girenlerin geçtiği tarafında bir nokta) birlikte kaydedilir."""
        c = cihazlar.cizgi_dogrula(cizgi)
        yon = cihazlar.yon_dogrula(yon, c)
        if not all(p[1] <= self.boyut[1] for p in c):
            raise ValueError("Geçersiz çizgi.")
        if self.ana:
            self._ayar_yaz(cizgi=c, yon=yon)
        else:
            cihazlar.kamera_guncelle({"id": self.kid, "cizgi": c, "yon": yon})
        self.cizgi_uygula(c, yon)

    def cizgi_uygula(self, cizgi, yon):
        if (cizgi, yon) == (self.cizgi, self.yon):
            return
        self.cizgi, self.yon = cizgi, yon
        for iz in list(self.izler):                  # eski çizgiye göre "uzakta" sayılan kişi yeni çizgide geçmiş görünmesin
            iz.pop("son_uzak", None)

    def _ayar_yaz(self, **k):
        a = _ayar_oku()
        a.update(k)
        _yaz(AYAR, a)

    def sistem_ayarla(self, acik):
        """Ana anahtar. Kapalı: kameraya bağlanılmaz, kimse takip edilmez, yüz aranmaz, otomatik kapı tetiği yok."""
        if not isinstance(acik, bool):
            raise ValueError("Geçersiz değer.")
        a = _ayar_oku()
        _SISTEM["acik"] = acik            # tüm kameralar
        AYAR.parent.mkdir(parents=True, exist_ok=True)
        a.update(sistem_acik=acik)
        _yaz(AYAR, a)
        for c in list(_ORNEKLER) + [self]:
            c.durum["baglanti"] = "açılıyor" if acik else "kapatılıyor"
            c._uyan.set()
        return {"acik": acik}

    def takvim_degisti(self):
        """Arayüzden takvim kaydedilince: mesai dışı bekleyişi hemen yeniden değerlendirilsin."""
        self._uyan.set()

    def sistem(self):
        uyarilar = kapi.uyarilar()
        for c in list(_ORNEKLER):
            if c.acik and c._eski_bas and time.time() - c._eski_bas > 10:
                uyarilar.append(f"{c.ad}: görüntü {c._kare_yasi():.0f} sn geriden geliyor (en çok {kapi.ESKI_KARE_SN:g} sn). "
                                "Kapı otomatik açılmıyor.")
        return {"acik": self.acik, "baglanti": self.durum["baglanti"], "mod": self.durum.get("mod"), "uyarilar": uyarilar}

    def _kare_yasi(self, t=None):
        """İşlenen karenin yaşı (sn). Arşivden okurken kare zamanı kayıt anıdır; canlı yayında okunma anıdır, yayının
        kendi gerisi ayrıca ölçülür (_akis["geri"]). İkisinden büyüğü alınır (arşivde aynı süre iki kez sayılmasın)."""
        return max(time.time() - (t or self.son_kare_t), self._akis["geri"])

    def olay_isaretle(self, v):
        """{id, kisi: isim | "__kayitsiz" | null(geri al)}. Doğru/yanlış, tahminle karşılaştırılarak bulunur.
        Eski biçim {id, durum: dogru|yanlis|null, gercek} de kabul edilir."""
        with self.kilit:
            o = next((o for o in self.olaylar if o["id"] == v.get("id")), None)
            if o is None:
                raise ValueError("Olay bulunamadı.")
            if "kisi" in v:
                kisi = v["kisi"]
            elif v.get("durum") == "dogru":
                kisi = o["isim"] or KAYITSIZ
            elif v.get("durum") == "yanlis":
                kisi = v.get("gercek") or KAYITSIZ
            else:
                kisi = None
            o.pop("otomatik", None)                  # kullanıcı karar verdi
            if kisi is None:
                o["kontrol"] = o["gercek"] = None
            else:
                o["gercek"] = None if kisi in (KAYITSIZ, KOTU, YUZSUZ) else kisi
                o["kontrol"] = ("kotu" if kisi == KOTU else "yuzsuz" if kisi == YUZSUZ
                                else "dogru" if o["gercek"] == o["isim"] else "yanlis")
            if o["kontrol"] in ("kotu", "yuzsuz"):                   # kim olduğu belli değil: yüz/imza tutulmaz
                if o.get("resim"):
                    (KLASOR / "yuz" / Path(o["resim"]).name).unlink(missing_ok=True)
                    o["resim"] = None
                (KLASOR / "imza" / f"{o['id']}.npy").unlink(missing_ok=True)
            # Kayıtsız veriler saklama süresince yeni kişi olarak eklenebilsin.
            _yaz(OLAYLAR, self.olaylar)
        galeri_sifirla()                        # yeni işaret hemen tanımaya girsin

    def kisi_adlandir(self, eski, yeni):
        """Kişinin adı değişti: canlı geçişleri ve yüz şablonu yeni ada taşınır."""
        with self.kilit:
            degisti = False
            for o in self.olaylar:
                for y in (o, o.get("golge") or {}):
                    for a in ("isim", "gercek", "en_yakin"):
                        if y.get(a) == eski:
                            y[a] = yeni
                            degisti = True
            if degisti:
                _yaz(OLAYLAR, self.olaylar)
            sablon.adlandir(eski, yeni)
        galeri_sifirla()

    def yeni_kisi_ekle(self, isim, idler):
        """Kullanıcının seçtiği kayıtsız canlı geçişleri yerel tanıma galerisine alır."""
        with self.kilit:
            secilen = [o for o in self.olaylar if o.get("id") in idler]
            if len(secilen) != len(set(idler)) or not secilen:
                raise ValueError("Seçilen kayıtsız kayıt bulunamadı.")
            for o in secilen:
                if o.get("yon") != "geliyor" or not o.get("yuz_sayisi") or not (KLASOR / "imza" / f"{o['id']}.npy").is_file():
                    raise ValueError("Seçilen kayıtta tanıma için yüz verisi yok.")
                if o.get("gercek") or o.get("kontrol") not in (None, "kayitsiz", "yanlis"):
                    raise ValueError("Yalnızca tanınmayan ya da yanlış kişi sanılan kayıtlar eklenebilir.")
            d = birlestir.oku(birlestir.KISILER, {"kisiler": []})
            if any(k["isim"].casefold() == isim.casefold() for k in d["kisiler"]):
                raise ValueError("Bu isim zaten kayıtlı.")
            d["kisiler"].append({"isim": isim, "eklenme": datetime.now().isoformat(timespec="seconds")})
            d["kisiler"].sort(key=lambda k: k["isim"].casefold())
            _yaz(birlestir.KISILER, d)
            for o in secilen:     # yanlış kişi sanılmış geçiş "yanlis" kalır (tahmin yanlıştı), gerçek kişi = yeni kişi
                o.update(kontrol="yanlis" if o.get("kontrol") == "yanlis" else "dogru", gercek=isim, otomatik=False)
            _yaz(OLAYLAR, self.olaylar)
        galeri_sifirla()
        return {"eklenen": len(secilen)}

    def mjpeg(self, wfile, durdur):
        """Arayüze işaretli görüntüyü multipart JPEG olarak akıtır."""
        son = -1
        while not durdur():
            with self.goruntu_kosul:
                self.goruntu_kosul.wait_for(lambda: self.goruntu is not None and self.goruntu_no != son, timeout=5)   # görüntü yokken boşa dönmesin
                if self.goruntu_no == son or self.goruntu is None:
                    continue
                jpg, son = self.goruntu, self.goruntu_no
            wfile.write(b"--kare\r\nContent-Type: image/jpeg\r\nContent-Length: " + str(len(jpg)).encode() + b"\r\n\r\n" + jpg + b"\r\n")
            wfile.flush()

    # ------------------------------------------------------------ yayın okuma
    @staticmethod
    def mesaide(simdi=None):
        return takvim.sistem_calisir(simdi)

    def _mesai_disi_goruntu(self, satirlar=None):
        g = np.full((540, GOSTER_GEN, 3), 24, np.uint8)
        for i, (yazi, olcek) in enumerate(satirlar or [("Calisma saatleri disinda", 1.0),
                                            (f"Siradaki acilis: {_ascii(takvim.sonraki_acilis() or '-')}", 0.7)]):
            (w, _), _ = cv2.getTextSize(yazi, cv2.FONT_HERSHEY_SIMPLEX, olcek, 2)
            cv2.putText(g, yazi, ((GOSTER_GEN - w) // 2, 250 + i * 50), cv2.FONT_HERSHEY_SIMPLEX, olcek, (200, 200, 200), 2, cv2.LINE_AA)
        with self.goruntu_kosul:
            self.goruntu, self.goruntu_no = cv2.imencode(".jpg", g)[1].tobytes(), self.goruntu_no + 1
            self.goruntu_kosul.notify_all()

    def _oku_islem(self):
        """Yayını ayrı okuyucu işleminden (okuyucu.py) al: mesai/ana anahtar sürdükçe en yeni kareyi işleyiciye ver.
        Kare zamanı = okuyucunun kareyi çözdüğü an (ana işlem takılsa da kayma olmaz); akış gerisi okuyucudan gelir."""
        self._yeniden = False
        self.durum.pop("kaynak", None)
        o = okuyucu.Okuyucu(self.luxriot, f"faceid_{self.kid}_{os.getpid()}_{int(time.time())}", self.kid)
        o.sifre_red = self._sifre_red
        try:
            o.baslat()
            self.durum["baglanti"] = "bağlanıyor"
            sira, son_kare_an, okunan0, t_okunan = 0, time.time(), 0, time.time()
            while self._calis and self.acik and self.mesaide() and not self._yeniden:
                for m in o.mesajlar():
                    if m.get("tur") == "gunluk":
                        self._gunluk(m.get("metin", ""))
                    elif m.get("tur") == "kaynak":
                        self.durum["kaynak"] = m.get("ad")          # şu an görüntü nereden geliyor (hibritte değişir)
                    elif m.get("tur") == "sifre":
                        self._sifre_red = o.sifre_red = True
                    elif m.get("tur") == "kopma":
                        self._istat["kopma"] += 1
                        self.durum["baglanti"] = "yeniden bağlanıyor"
                if self._sifre_red and self.kaynak == "rtsp":
                    break                                    # yedek yok, şifre yanlış: _oku bekletir
                k = o.kare(sira)
                if k is None:
                    if time.time() - son_kare_an > AKIS_DONMA_SN + 15 or not o.calisiyor():
                        self._gunluk("okuyucu işlemi yanıt vermiyor: yeniden başlatılıyor")
                        self._istat["kopma"] += 1
                        o.durdur()
                        o.baslat()
                        son_kare_an = time.time()
                    time.sleep(0.004)
                    continue
                sira, img, t, geri = k
                son_kare_an = time.time()
                self.durum["baglanti"] = "bağlı"
                a = self._akis
                a["geri"] = geri
                a["geri_max"] = max(a["geri_max"], geri)
                if time.time() - t_okunan >= 1:             # okunan fps: okuyucunun kendi sayacından
                    n = o.okunan()
                    a["okunan"] += max(0, n - okunan0)
                    okunan0, t_okunan = n, time.time()
                self.boyut = (img.shape[1], img.shape[0])
                with self.kare_kosul:
                    self.son_kare, self.son_kare_t = img, t
                    self.kare_kosul.notify()
        except Exception as e:      # noqa: BLE001
            self._gunluk(f"okuyucu işlemi hatası: {e!r}")
            time.sleep(3)
        finally:
            o.kapat()

    def _oku(self):
        while self._calis:
            if not self.acik:                       # ana anahtar kapalı: kameraya bağlanma, hiçbir şey yapma
                if self.durum["baglanti"] != "sistem kapalı":
                    self.durum.update(baglanti="sistem kapalı", fps=0.0, kisi=0, mod="kapalı")
                    self._mesai_disi_goruntu([("FaceID KAPALI", 1.1), ("Takip, yuz tanima ve kapi tetigi durduruldu", 0.7)])
                self._uyan.wait(20)
                self._uyan.clear()
                continue
            if not self.mesaide():                  # mesai dışı: kameraya bağlanma, işlemciyi kullanma
                metin = f"mesai dışı (sıradaki açılış {takvim.sonraki_acilis() or '—'})"
                if self.durum["baglanti"] != metin:      # takvim değişince/gün dönünce yazı da güncellenir
                    self.durum.update(baglanti=metin, fps=0.0, kisi=0, mod="kapalı")
                    self._mesai_disi_goruntu()
                self._uyan.wait(20)
                self._uyan.clear()
                continue
            if self.kaynak == "yok":                 # yeni kurulum: ana kamera henüz bağlanmadı
                if self.durum["baglanti"] != KAMERA_YOK:
                    self.durum.update(baglanti=KAMERA_YOK, fps=0.0, kisi=0, mod="kapalı")
                    self._mesai_disi_goruntu([("Kamera baglanmadi", 1.0), ("Cihazlar > Baglanti ayarlari", 0.7)])
                self._uyan.wait(20)
                self._uyan.clear()
                continue
            if self._sifre_red and self.kaynak == "rtsp":
                if self.durum["baglanti"] != SIFRE_RED:
                    self.durum.update(baglanti=SIFRE_RED, fps=0.0, kisi=0, mod="kapalı")
                    self._mesai_disi_goruntu([("Kamera sifresi kabul edilmedi", 1.0), ("Cihazlar sayfasinda Baglanti'dan duzeltin", 0.7)])
                self._uyan.wait(20)
                self._uyan.clear()
                continue
            self._oku_islem()

    def _modeller(self):
        self.kisi_net = motor.Model(YOLOX)
        self.yuz_det = cv2.FaceDetectorYN.create(YUNET, "", (320, 320), YUZ_ESIK)
        self.yuz_kontrol = cv2.FaceDetectorYN.create(YUNET, "", (224, 224), 0.3)
        self.imza_motor = motor.Imza(birlestir.AURAFACE)
        self._imza_havuz = ThreadPoolExecutor(IMZA_ISCI, thread_name_prefix=f"imza-{self.kid}")
        self._bekleyen = []                       # (future, iz, hiza, puan): çıkarılmakta olan yüz imzaları
        self._gunluk(f"motor: {motor.MOTOR}, model iş parçacığı {motor.IS_PARCACIGI}, imza işçisi {IMZA_ISCI}, "
                     f"ilgi bölgesi {self._ilgi or 'tüm görüntü'}")
        grids, strides = [], []
        for s in (8, 16, 32):
            n = 640 // s
            yv, xv = np.meshgrid(np.arange(n), np.arange(n), indexing="ij")
            grids.append(np.stack((xv, yv), 2).reshape(-1, 2))
            strides.append(np.full((n * n, 1), s))
        self.grid = np.concatenate(grids).astype(np.float32)
        self.stride = np.concatenate(strides).astype(np.float32)

    @property
    def _ilgi(self):
        return ILGI_BOLGE if self.ana else None        # her karede okunur (ayar_yenile)

    def _kisiler(self, img):
        """Kişi kutuları (KISI_ESIK üstü). KISI_DUSUK..KISI_ESIK arası kutular self._dusuk'a (sadece süren izi taşır).
        İlgi bölgesi varsa YOLOX yalnız o bölgeye bakar (boş duvar atlanır, kişiler YOLOX girişinde daha büyük)."""
        H, W = img.shape[:2]
        ox, oy = 0, 0
        ilgi = self._ilgi                    # bir kez al: ayar kare ortasında değişebilir
        if ilgi:
            x0, y0, x1, y1 = ilgi
            ox, oy = min(x0, W - 1), min(y0, H - 1)
            img = img[oy:min(y1, H), ox:min(x1, W)]
        h, w = img.shape[:2]
        r = min(640 / h, 640 / w)
        pad = np.full((640, 640, 3), 114, np.uint8)
        pad[: int(h * r), : int(w * r)] = cv2.resize(img, (int(w * r), int(h * r)))
        out = self.kisi_net.calistir(cv2.dnn.blobFromImage(pad, 1.0, (640, 640), swapRB=False))[0]
        xy = (out[:, :2] + self.grid) * self.stride
        wh = np.exp(out[:, 2:4]) * self.stride
        skor = out[:, 4] * out[:, 5]

        def kutula(sec, esik):
            if not sec.any():
                return []
            k = np.concatenate([xy[sec] / r - wh[sec] / r / 2, wh[sec] / r], 1)
            s = skor[sec]
            sonuc = []
            for i in np.array(cv2.dnn.NMSBoxes(k.tolist(), s.tolist(), esik, KISI_NMS)).flatten():
                x, y, bw, bh = k[i]
                a0, b0, a1, b1 = max(0, x), max(0, y), min(w, x + bw), min(h, y + bh)
                if a1 - a0 > 12 and b1 - b0 > 30:
                    sonuc.append([float(a0 + ox), float(b0 + oy), float(a1 + ox), float(b1 + oy)])
            return sonuc

        sonuc = kutula(skor > KISI_ESIK, KISI_ESIK)
        self._dusuk = [d for d in kutula((skor > KISI_DUSUK) & (skor <= KISI_ESIK), KISI_DUSUK)
                       if all(_iou(d, k) < 0.5 for k in sonuc)]
        return sonuc

    @staticmethod
    def _bas_uzaklik(fx, fy, k):
        """Yüz merkezinin kişi kutusunun baş noktasına (üst orta) uzaklığı, kutu genişliğine göre."""
        return float(np.hypot(fx - (k[0] + k[2]) / 2, fy - (k[1] + 0.08 * (k[3] - k[1])))) / max(k[2] - k[0], 1)

    def _yuz(self, img, k, digerleri=()):
        """Kişi kutusunun baş bölgesinde yüz ara. Döner: (224 hizalı yüz, genişlik px, yan, skor) ya da None.
        Arama bölgesi kutudan taşar; arka arkaya yürüyenlerde öndekinin yüzü de bölgeye girer. Bu yüzden en yüksek
        skorlu değil, BU kişinin başına en yakın yüz seçilir; yüz başka bir kişinin başına daha yakınsa alınmaz."""
        h, w = img.shape[:2]
        x0, y0, x1, y1 = k
        bw, bh = x1 - x0, y1 - y0
        cx0, cy0 = int(max(0, x0 - 0.15 * bw)), int(max(0, y0 - 0.1 * bh))
        cx1, cy1 = int(min(w, x1 + 0.15 * bw)), int(min(h, y0 + 0.55 * bh))
        if cx1 - cx0 < 12 or cy1 - cy0 < 12:
            return None
        parca = img[cy0:cy1, cx0:cx1]
        olcek = float(np.clip(200 / parca.shape[1], 1.0, 4.0))
        buyuk = cv2.resize(parca, None, fx=olcek, fy=olcek, interpolation=cv2.INTER_CUBIC)
        self.yuz_det.setInputSize((buyuk.shape[1], buyuk.shape[0]))
        _, yy = self.yuz_det.detect(buyuk)
        if yy is None or not len(yy):
            return None
        uygun = []
        for r in yy:
            if r[-1] < YUZ_KABUL:
                continue
            fx, fy = cx0 + (r[0] + r[2] / 2) / olcek, cy0 + (r[1] + r[3] / 2) / olcek
            if not x0 <= fx <= x1:                     # yüz merkezi kişinin kendi kutusunda olmalı
                continue
            d = self._bas_uzaklik(fx, fy, k)
            if any(o[0] <= fx <= o[2] and o[1] - 0.1 * (o[3] - o[1]) <= fy <= o[3] and self._bas_uzaklik(fx, fy, o) < d
                   for o in digerleri):
                continue                               # başka birinin başı daha yakın: onun yüzü
            uygun.append((d, -r[-1], r))
        if not uygun:
            return None
        y = min(uygun, key=lambda a: a[:2])[2]
        noktalar = np.array(y[4:14], np.float32).reshape(5, 2) / olcek + [cx0, cy0]
        M, _ = cv2.estimateAffinePartial2D(noktalar, SABLON, method=cv2.LMEDS)
        if M is None:
            return None
        hiza = cv2.warpAffine(img, M, (224, 224), flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_REFLECT)
        if not self._gercek_yuz(hiza):
            return None
        sag, sol, burun = noktalar[0], noktalar[1], noktalar[2]
        ga = float(np.linalg.norm(sol - sag))
        yan = abs(float(burun[0] - (sag[0] + sol[0]) / 2)) / max(ga, 1)
        return hiza, float(y[2] / olcek), yan, float(y[-1])

    def _gercek_yuz(self, hiza):
        """Hizalı görüntüde yüz yeniden bulunuyor ve noktalar şablona oturuyor mu (kafa arkası/tepesi elenir)."""
        _, yy = self.yuz_kontrol.detect(hiza)
        if yy is None or not len(yy):
            return False
        y = max(yy, key=lambda r: r[-1])
        sapma = float(np.linalg.norm(np.array(y[4:14], np.float32).reshape(5, 2) - SABLON, axis=1).mean())
        return y[-1] >= TEKRAR_SKOR and sapma <= TEKRAR_SAPMA

    def _imza(self, img224):
        """AuraFace imzası (yüz + ayna). motor.Imza; OpenCV yoluyla aynı sonucu verir."""
        return self.imza_motor.cikar(img224)

    def _imza_uygula(self, iz, imza, hiza, puan):
        yuzler = iz.setdefault("yuzler", [])
        yuzler.append((puan, imza))
        yuzler.sort(key=lambda x: -x[0])
        del yuzler[MAX_IMZA:]
        iz["imzalar"] = [e for _, e in yuzler]
        if puan > iz["en_iyi_puan"]:
            iz["en_iyi"], iz["en_iyi_puan"] = hiza, puan
        iz["isim"], iz["skor"] = self._tani(iz)

    def _imza_topla(self, bekle_iz=None):
        """Biten imzaları izlerine işler. bekle_iz verilirse o izin bekleyen imzaları bitene kadar beklenir
        (olay kaydedilmeden önce: hiçbir yüz kaybolmasın)."""
        kalan = []
        for f, iz, hiza, puan in self._bekleyen:
            if bekle_iz is not None and iz is bekle_iz:
                try:
                    f.result(timeout=5)
                except Exception:                # noqa: BLE001
                    pass
            if not f.done():
                kalan.append((f, iz, hiza, puan))
                continue
            try:
                self._imza_uygula(iz, f.result(), hiza, puan)
                self._istat["imza"] += 1
            except Exception as e:               # noqa: BLE001
                self._gunluk(f"imza hatası: {e!r}")
        self._bekleyen = kalan

    def _galeri_tazele(self):
        """İşaretli geçişlerin imzaları (kişi başına). 30 sn'de bir yenilenir (yeni işaretler de girsin).
        Tüm kameralarda ortak: bir kamera yeniler, diğerleri aynı galeriyi kullanır (havuz.json'a tek yazan olur).
        Kurulum arka plan iş parçacığında: ~0.1 sn sürüyor ve kayıt sayısıyla büyüyor, kare işleme
        onu beklemesin; kurulurken eski galeri kullanılır. Galeri hiç yokken (açılışta) ilk kurulum beklenir."""
        self._galeri = _GALERI["g"]
        if time.time() - _GALERI["t"] < 30:
            return
        with _GALERI_KILIT:
            if _GALERI["kuruluyor"] or time.time() - _GALERI["t"] < 30:
                return
            _GALERI["t"] = time.time()
            _GALERI["kuruluyor"] = True
        if _GALERI["g"]:
            threading.Thread(target=self._galeri_kur, daemon=True, name="galeri-kur").start()
        else:
            self._galeri_kur()
            self._galeri = _GALERI["g"]

    def _galeri_kur(self):
        try:
            gal = self._galeri_yenile()
            if gal is not None:
                _GALERI["g"] = gal
        except Exception as e:      # noqa: BLE001  galeri kurulamazsa eskisiyle devam
            self._gunluk(f"galeri kurulamadı: {e!r}")
        finally:
            _GALERI["kuruluyor"] = False

    def _galeri_yenile(self):
        """Galeriyi kurar ve döndürür (self._galeri'ye yazmaz; _galeri_kur yayar). Önbellek yoksa None."""
        onb = birlestir._onbellek
        if onb is None:
            return None
        etiket = birlestir.oku(birlestir.ETIKETLER, {})
        kisiler = sablon.kayitli_kisiler()     # okunamazsa hata: eski galeriyle devam, havuza dokunulmaz
        try:                                   # kişi başına çapa + güncel örnek havuzu (sablon.py)
            with self.kilit:
                olaylar = [dict(o) for o in self.olaylar]
            gal = sablon.galeri(onb, etiket, olaylar, kisiler)
            if gal:
                return gal
        except Exception as e:      # noqa: BLE001  havuz okunamazsa tanıma durmasın: eski yönteme dön
            self._gunluk(f"şablon havuzu kullanılamadı, eski galeri: {e!r}")
        galeri = [(etiket[g["anahtar"]], g["E"]) for g in onb[1]
                  if etiket.get(g["anahtar"]) not in (None, birlestir.KULLANILMAYACAK)]
        with self.kilit:
            isaretli = [(o["gercek"] or (o["isim"] if o["kontrol"] == "dogru" else None), o["id"]) for o in self.olaylar if o.get("kontrol")]
        for isim, oid in isaretli:
            yol = KLASOR / "imza" / f"{oid}.npy"
            if isim in kisiler and yol.exists():
                galeri.append((isim, sablon.temiz(np.load(yol))))
        return galeri

    def _tani(self, iz):
        if not iz["imzalar"] or not self._galeri:
            return None, 0.0
        E = np.stack(iz["imzalar"])
        skor, yuz_en = {}, {}                  # yuz_en: kişi -> her yüzün o kişiye en yüksek benzerliği
        for isim, G in self._galeri:
            S = E @ G.T
            k = max(1, min(S.size // 4, 6))
            s = float(np.sort(S.ravel())[-k:].mean())
            skor[isim] = max(skor.get(isim, -1.0), s)
            m = S.max(1)
            yuz_en[isim] = np.maximum(yuz_en[isim], m) if isim in yuz_en else m
        en = max(skor, key=skor.get)
        iz["en_yakin"] = en
        iz["ikinci_skor"] = round(max((v for k, v in skor.items() if k != en), default=-1.0), 3)
        # Yüz oylaması: yüzlerin en az yarısı en çok bu kişiye benzemeli. Arka arkaya yürüyen iki kişide
        # öndekinin yüzü arkadakinin izine karışınca tek yüz bütün izi o kişi yapar (ikinci, sahte giriş).
        en_cok = np.argmax(np.stack([yuz_en[a] for a in skor]), 0)
        oy = int((en_cok == list(skor).index(en)).sum())
        iz["oy"] = (oy, len(E))
        if oy < (len(E) + 1) // 2:
            return None, round(skor[en], 3)
        return (en if skor[en] >= birlestir.ESIKLER["tanima"] else None), round(skor[en], 3)

    def _takip(self, t, kisiler):
        aktif = [iz for iz in self.izler if t - iz["son_t"] <= IZ_KOPMA_SN]

        def tahmin(iz):
            """İzin bu andaki tahmini kutusu (son hızına göre kaydırılmış). Kareler seyrekleşince takibi tutar."""
            b = iz["kutu"]
            vx, vy = iz.get("hiz", (0.0, 0.0))
            dt = min(t - iz["son_t"], 1.0)
            return [b[0] + vx * dt, b[1] + vy * dt, b[2] + vx * dt, b[3] + vy * dt]

        ciftler = []
        for i, k in enumerate(kisiler):
            for iz in aktif:
                b, p = iz["kutu"], tahmin(iz)
                d = min(np.hypot((k[0] + k[2] - b[0] - b[2]) / 2, (k[1] + k[3] - b[1] - b[3]) / 2),
                        np.hypot((k[0] + k[2] - p[0] - p[2]) / 2, (k[1] + k[3] - p[1] - p[3]) / 2)) / max(b[3] - b[1], 1)
                iou = max(_iou(k, b), _iou(k, p))
                if iou > 0.1 or d < 0.6:
                    ciftler.append((iou - 0.3 * d, i, iz))
        eslesen, kullanilan = [None] * len(kisiler), set()
        for _, i, iz in sorted(ciftler, key=lambda c: -c[0]):
            if eslesen[i] is None and id(iz) not in kullanilan:
                eslesen[i] = iz
                kullanilan.add(id(iz))
        # ikinci tur: eşleşmeyen tespitler, eşleşmeyen izlerin TAHMİNİ yerine yakınsa (kare seyrekleşmesi / hızlı yürüyüş)
        gevsek = []
        for i, k in enumerate(kisiler):
            if eslesen[i] is not None:
                continue
            for iz in aktif:
                if id(iz) in kullanilan:
                    continue
                p = tahmin(iz)
                d = np.hypot((k[0] + k[2] - p[0] - p[2]) / 2, (k[1] + k[3] - p[1] - p[3]) / 2) / max(iz["kutu"][3] - iz["kutu"][1], 1)
                if d < TAHMIN_ESIK:
                    gevsek.append((d, i, iz))
        for d, i, iz in sorted(gevsek, key=lambda c: c[0]):
            if eslesen[i] is None and id(iz) not in kullanilan:
                eslesen[i] = iz
                kullanilan.add(id(iz))
        # üçüncü tur (ByteTrack yaklaşımı): hâlâ eşleşmeyen izler, düşük güvenli tespitlerle (örtüşen /
        # yarı kapanan kişi) eşleşebilir. Düşük güvenli tespit YENİ iz açmaz; eşleşmeyenler atılır.
        dusuk, self._dusuk = self._dusuk, []
        if dusuk:
            adaylar = []
            for j, k in enumerate(dusuk):
                for iz in aktif:
                    if id(iz) in kullanilan:
                        continue
                    o = max(_iou(k, iz["kutu"]), _iou(k, tahmin(iz)))
                    if o > 0.3:
                        adaylar.append((o, j, iz))
            alinan = set()
            for o, j, iz in sorted(adaylar, key=lambda c: -c[0]):
                if j not in alinan and id(iz) not in kullanilan:
                    alinan.add(j)
                    kullanilan.add(id(iz))
                    kisiler.append(dusuk[j])          # kare_isle izler/kisiler'i birlikte kullanır: aynı sırada eklenir
                    eslesen.append(iz)
                    self._istat["dusuk"] += 1
        for i, k in enumerate(kisiler):
            iz = eslesen[i]
            if iz is None:
                iz = {"id": self.sonraki_iz, "ilk_t": t, "imzalar": [], "en_iyi": None, "en_iyi_puan": -1,
                      "isim": None, "skor": 0.0, "olay": None, "ayak": None}
                self.sonraki_iz += 1
                self.izler.append(iz)
                self._istat["yeni_iz"] += 1
            elif t > iz["son_t"]:                    # hız (piksel/sn), yumuşatılmış
                dt = t - iz["son_t"]
                vx = ((k[0] + k[2]) - (iz["kutu"][0] + iz["kutu"][2])) / 2 / dt
                vy = ((k[1] + k[3]) - (iz["kutu"][1] + iz["kutu"][3])) / 2 / dt
                ox, oy = iz.get("hiz", (vx, vy))
                iz["hiz"] = (0.5 * ox + 0.5 * vx, 0.5 * oy + 0.5 * vy)
            iz["kutu"], iz["son_t"] = k, t
            iz["ayak"] = ((k[0] + k[2]) / 2, k[3])
            yan = _taraf(iz["ayak"], *self.cizgi) * _taraf(self._kamera_noktasi(), *self.cizgi)     # 0: tam çizginin üstünde
            icerde = self._cizgiden_uzak(iz["ayak"]) / max(k[3] - k[1], 1) if yan > 0 else 0.0       # çizginin ne kadar içinde (boyuna oran)
            iz.setdefault("gelen", icerde < CIKAN_BAS_PAY)      # ilk kez belirgin biçimde içeride görüldü: çıkan kişi
            if yan < 0:
                iz["son_uzak"] = iz["ayak"]
            elif yan > 0 and iz["olay"] is None and iz.get("son_uzak") and (iz["gelen"] or icerde >= CIKAN_DONUS_PAY) and _kesisir(iz["son_uzak"], iz["ayak"], *self._genis_cizgi()):
                # sadece kameraya doğru gelenler (uzak taraftan kamera tarafına geçti); uzaklaşanlar hiç kaydedilmez
                iz["olay"] = {"t": t, "yon": "geliyor"}
                self._istat["olay"] += 1
            eslesen[i] = iz
        # bitmiş izleri ve süresi dolan olayları kapat
        for iz in list(self.izler):
            bitti = t - iz["son_t"] > IZ_KOPMA_SN
            if iz["olay"] and not iz["olay"].get("kapandi") and (bitti or t - iz["olay"]["t"] > OLAY_KAPANIS_SN):
                if self._bekleyen:
                    self._imza_topla(bekle_iz=iz)       # çıkarılmakta olan yüzleri de olaya kat
                self._olay_kaydet(iz)
            if bitti:
                if not iz["olay"] and len(iz.get("imzalar", [])) >= 3:   # yüzü görülmüş ama geçiş sayılmamış iz
                    self._gunluk(f"geçiş sayılmayan iz {iz['id']}: {len(iz['imzalar'])} yüz, en yakın {iz.get('en_yakin')} "
                                 f"skor {iz['skor']}, uzak tarafta görüldü={bool(iz.get('son_uzak'))}, son ayak {tuple(round(v) for v in iz['ayak'])}")
                self.izler.remove(iz)
        return eslesen

    def kapi_esitle(self, bagli_kapi=...):
        """Ana kamera -> ana kapı (sabit). Ek kamera -> bağlı kapı SADECE kapı "otomatik" ve etkin ise;
        yoksa None (kapıya komut gitmez). Cihazlar kaydı değişince galeri.kameralari_esitle çağırır.
        Asıl kilitler yine kapi.otomatik_ac'ta (kayıt her tetikte yeniden okunur)."""
        if bagli_kapi is not ...:
            self.bagli_kapi = bagli_kapi
        if self.calisma != "kapi":               # yalnız görüntü / yalnız tanıma: bu kamera kapı açmaz
            self.otomatik_kapi = None
            return
        if self.ana:
            self.otomatik_kapi = cihazlar.ANA_KAPI
            return
        k = cihazlar.kapi_bul(self.bagli_kapi) if self.bagli_kapi else None
        self.otomatik_kapi = k["id"] if k and k.get("etkin") and k.get("mod") == "otomatik" else None

    def _tetik_kontrol(self, iz, t):
        """Kapı tetiği: kişi çizgiyi kameraya doğru geçti VE kayıtlı kişi olarak tanındı (hangisi sonra olursa,
        geçişten en fazla OLAY_KAPANIS_SN sonra). Geçiş başına bir kez. Kapı/bekleme kilitleri kapi.py'de."""
        if not self.otomatik_kapi:          # bu kameraya otomatik açılan kapı bağlı değil
            return
        o = iz["olay"]
        if not self.acik or not o or o.get("kapandi") or not iz["isim"] or t - o["t"] > OLAY_KAPANIS_SN:
            return
        self._golge_kontrol(iz, o, t)
        if o.get("tetik"):
            return
        g = guven(iz["skor"])
        if g < kapi.MIN_GUVEN:               # henüz yeterince emin değil: yaklaştıkça yüz netleşir, bekle
            return
        if GOLGE_KAPIDA:                      # belirsiz bölgede (0.46-0.53) fark + yüz şartı; yeni yüzlerle yeniden denenir
            acar, neden = self._golge_kural(iz["skor"], iz.get("ikinci_skor"), len(iz["imzalar"]))
            if not acar:
                o["kural_bekle"] = neden
                return
        yas = self._kare_yasi(t)
        if yas > kapi.ESKI_KARE_SN:           # görüntü geride: kişi gitmiş olabilir. Güncel kare gelirse yeniden denenir
            o["eski_goruntu"] = round(yas, 1)
            return
        o["tetik"] = {"durum": "gonderiliyor", "neden": "", "zaman": ""}
        isim, skor, olay_t, hedef = iz["isim"], iz["skor"], o["t"], self.otomatik_kapi

        def gonder():                         # gerçek komut beklerse görüntü işleme durmasın
            if self.ana:
                o["tetik"] = kapi.tetikle(isim, skor, olay_t=olay_t, guven=g, kare_t=t)
            else:
                o["tetik"] = kapi.otomatik_ac(hedef, self.kid, isim, skor, guven=g, olay_t=olay_t, kare_t=t)
            if o["tetik"].get("durum") in ("gonderildi", "deneme"):
                self._son_acilis = (olay_t, isim)
        threading.Thread(target=gonder, daemon=True, name="kapi-tetik").start()

    @staticmethod
    def _golge_kural(skor, ikinci, yuz):
        """Gölge kural: (açar mı, hangi kural / neden açmaz). GOLGE_KAPIDA ile kapıda uygulanır."""
        if skor is None:
            return False, "skor yok"
        if skor >= GOLGE_YUKSEK:
            return True, "yuksek"
        if skor < GOLGE_GRI:
            return False, f"skor {skor} < {GOLGE_GRI}"
        fark = skor - (ikinci if ikinci is not None else -1.0)
        if fark < GOLGE_FARK:
            return False, f"fark {fark:.3f} < {GOLGE_FARK}"
        if yuz < GOLGE_YUZ:
            return False, f"yuz {yuz} < {GOLGE_YUZ}"
        return True, "gri"

    def _golge_kontrol(self, iz, o, t):
        """Yeni kuralın bu geçişte kapıyı ne zaman açacağını olaya yazar (ilk "açar" anı). Gerçek tetik etkilenmez."""
        if (o.get("golge") or {}).get("acar"):
            return
        try:
            acar, kural = self._golge_kural(iz["skor"], iz.get("ikinci_skor"), len(iz["imzalar"]))
            if acar:
                o["golge"] = {"acar": True, "kural": kural, "isim": iz["isim"], "skor": iz["skor"],
                              "ikinci_skor": iz.get("ikinci_skor"), "yuz": len(iz["imzalar"]), "sn": round(t - o["t"], 2)}
        except Exception as h:                # gölge ölçüm asla canlıyı durdurmasın
            self._gunluk(f"gölge kural hatası: {h!r}")

    def _kamera_noktasi(self):
        """Çizginin bu noktanın olduğu tarafına geçen kişi "geliyor" sayılır. Çizerken yön gösterildiyse o nokta,
        yoksa (eski kayıt) kameranın bulunduğu kenarın ortası."""
        if self.yon:
            return tuple(self.yon)
        fx, fy = TARAF_NOKTA[self.taraf]
        return (fx * self.boyut[0], fy * self.boyut[1])

    def _cizgiden_uzak(self, p):
        a, b = self.cizgi
        return abs(_taraf(p, a, b)) / max(float(np.hypot(b[0] - a[0], b[1] - a[1])), 1.0)

    def _genis_cizgi(self):
        (ax, ay), (bx, by) = self.cizgi
        dx, dy = (bx - ax) * CIZGI_PAY, (by - ay) * CIZGI_PAY
        return (ax - dx, ay - dy), (bx + dx, by + dy)

    def _olay_kaydet(self, iz):
        iz["olay"]["kapandi"] = True
        iz["isim"], iz["skor"] = self._tani(iz)
        t = iz["olay"]["t"]
        zaman = datetime.fromtimestamp(t)
        oid = f"{zaman:%y%m%d%H%M%S}_{iz['id']}" if self.ana else f"{zaman:%y%m%d%H%M%S}_{self.kid}-{iz['id']}"
        resim = None
        if iz["imzalar"]:
            np.save(KLASOR / "imza" / f"{oid}.npy", np.stack(iz["imzalar"]).astype(np.float32))
        if iz["en_iyi"] is not None:
            resim = f"canli/yuz/{oid}.jpg"           # arayüzde /canli/yuz/... (data/ altından sunulur)
            cv2.imwrite(str(KLASOR / "yuz" / f"{oid}.jpg"), onarim.isik_duzelt(iz["en_iyi"]), [cv2.IMWRITE_JPEG_QUALITY, 90])
        bas = max(iz["ilk_t"] - 0.5, t - KLIP_ONCE_MAX)
        kareler = [(kt, jpg, kutular.get(iz["id"])) for kt, jpg, kutular in self.tampon if kt >= bas]
        klip = f"canli/klip/{oid}" if kareler else None
        if kareler:
            threading.Thread(target=self._klip_yaz, args=(oid, kareler, t, iz["isim"], iz["skor"]), daemon=True).start()
        o = {"id": oid, "t": t, "tarih": f"{zaman:%Y-%m-%d}", "saat": f"{zaman:%H:%M:%S}", "yon": iz["olay"]["yon"],
             "isim": iz["isim"], "skor": iz["skor"], "en_yakin": iz.get("en_yakin"), "ikinci_skor": iz.get("ikinci_skor"),
             "yuz_sayisi": len(iz["imzalar"]), "resim": resim,
             "klip": klip, "klip_kare": len(kareler), "kontrol": None, "gercek": None,
             "tetik": iz["olay"].get("tetik")}
        if not self.ana:
            o["kamera"] = self.kid
        if self.otomatik_kapi:                        # gölge kural sonucu olaya yazılır 
            golge = iz["olay"].get("golge")
            if not golge:
                golge = {"acar": False, "neden": (self._golge_kural(iz["skor"], iz.get("ikinci_skor"), len(iz["imzalar"]))[1]
                                                  if iz["isim"] else "tanınmadı")}
            o["golge"] = golge
            gercek = (o.get("tetik") or {}).get("durum")
            if bool(golge.get("acar")) != (gercek in ("gonderildi", "deneme", "gonderiliyor")):
                self._gunluk(f"gölge farkı {oid}: gerçek={gercek} gölge={golge}")
        if self.otomatik_kapi and iz["isim"] and not o.get("tetik"):           # tanındı ama güven %90'a hiç ulaşmadı: kapı açılmadı
            if iz["olay"].get("eski_goruntu"):                             # kural tuttu ama görüntü geriden geliyordu
                o["tetik"] = {"durum": "eski_goruntu", "neden": f"görüntü {iz['olay']['eski_goruntu']} sn geriden geliyordu "
                              f"(en çok {kapi.ESKI_KARE_SN:g} sn)", "zaman": ""}
            elif GOLGE_KAPIDA and guven(iz["skor"]) >= kapi.MIN_GUVEN:      # güven yeterliydi, belirsiz bölge şartı tutmadı
                o["tetik"] = {"durum": "belirsiz", "neden": "belirsiz skor: " + (iz["olay"].get("kural_bekle")
                              or self._golge_kural(iz["skor"], iz.get("ikinci_skor"), len(iz["imzalar"]))[1]), "zaman": ""}
            else:
                o["tetik"] = {"durum": "dusuk_guven", "neden": f"tanıma zayıf: skor {iz['skor']} (kapı eşiği %{kapi.MIN_GUVEN})", "zaman": ""}
        if not iz["imzalar"]:                         # yüz hiç görülmedi: kullanıcıya sorma, otomatik işaretle
            o.update(kontrol="yuzsuz", otomatik=True)
        elif not self._kesin(o):                      # yüz görüldü ama kayıtlı kimse değil (güven < %90): otomatik kayıtsız
            o.update(kontrol="kayitsiz", otomatik=True)   # fotoğraf/video KAYITSIZ_SAAT boyunca düzeltme için tutulur
        # Peşinden geçiş: başka biri için kapı açıldıktan sonra PESINDEN_SN içinde çizgiyi geçen ve kapıyı
        # kendisi açamayacak olan (tanınmadı / yetkisi yok / düşük güven / yüzü görülmedi) kişi. Kapıyı etkilemez, işaretlenir.
        acilis = self._son_acilis
        kendi = (o.get("tetik") or {}).get("durum")
        if (self.otomatik_kapi and acilis and 0 < o["t"] - acilis[0] <= PESINDEN_SN
                and kendi not in ("gonderildi", "deneme", "bekleme", "gonderiliyor", "eski_goruntu", "ayar_hatasi")):
            o["pesinden"] = {"kisi": acilis[1], "sn": round(o["t"] - acilis[0], 1)}
            self._istat["pesinden"] += 1
            self._gunluk(f"peşinden geçiş {oid}: {acilis[1]} için açılan kapıdan {o['pesinden']['sn']} sn sonra; "
                         f"kendi durumu {kendi or 'yok'}, en yakın {iz.get('en_yakin')}")
        with self.kilit:
            self.olaylar.append(o)
            _yaz(OLAYLAR, self.olaylar)

    def _klip_yaz(self, oid, kareler, gecis_t, isim, skor):
        """Geçiş kaydı: kareler JPEG olarak, kişinin kutusu ve zamanlar meta.json'da (kutuyu arayüz çizer)."""
        d = KLASOR / "klip" / oid
        d.mkdir(parents=True, exist_ok=True)
        for i, (_, jpg, _) in enumerate(kareler):
            (d / f"{i:03d}.jpg").write_bytes(jpg)
        _yaz(d / "meta.json", {"gecis_t": gecis_t, "isim": isim, "skor": skor, "genislik": GOSTER_GEN,
                               "yukseklik": round(GOSTER_GEN * self.boyut[1] / self.boyut[0]), "kamera": self.kid,
                               "cizgi": [[v * GOSTER_GEN / 1920 for v in p] for p in self.cizgi],
                               "kareler": [{"t": round(kt - kareler[0][0], 3), "kutu": k} for kt, _, k in kareler],
                               "gecis": round(gecis_t - kareler[0][0], 3)})

    def _temizlik_dongusu(self):
        """Sistem kapalı / mesai dışı olsa da saatte bir çalışır."""
        while self._calis:
            try:
                self._eski_klipleri_sil(zorla=True)
            except Exception as e:      # noqa: BLE001
                self.durum["hata"] = repr(e)
            try:
                self._sablon_bakim()
            except Exception as e:      # noqa: BLE001
                self._gunluk(f"şablon bakımı hatası: {e!r}")
            time.sleep(3600)

    def _sablon_bakim(self):
        """Sırası gelen kişide güncel yüz örneklerinin bir kısmını yeniler (sablon.aylik_bakim)."""
        if birlestir._onbellek is None:
            return
        etiket = birlestir.oku(birlestir.ETIKETLER, {})
        kisiler = {k["isim"] for k in birlestir.oku(birlestir.KISILER, {"kisiler": []})["kisiler"]}
        with self.kilit:
            olaylar = [dict(o) for o in self.olaylar]
        for satir in sablon.aylik_bakim(birlestir._onbellek, etiket, olaylar, kisiler):
            self._gunluk("şablon: " + satir)
        galeri_sifirla()

    def _eski_klipleri_sil(self, zorla=False, simdi=None):
        """Süresi dolan videoları (KLIP_GUN) ve fotoğrafları (FOTO_GUN) siler. Döner: (silinen video, silinen foto)."""
        if not zorla and time.time() - self._temizlik_t < 3600:
            return 0, 0
        self._temizlik_t = time.time()
        simdi = simdi or time.time()
        klip_sinir = simdi - min(KLIP_GUN, saklama.KAYIT_GUN) * 86400       # hiçbiri 30 günü aşamaz
        foto_sinir = simdi - min(FOTO_GUN, saklama.KAYIT_GUN) * 86400
        kayit_sinir = saklama.sinir(simdi)
        kayitsiz_sinir = simdi - KAYITSIZ_SAAT * 3600
        imza_sinir = simdi - max(KAYITSIZ_SAAT, 48) * 3600
        try:
            with self.kilit:
                olaylar = [dict(o) for o in self.olaylar]
            korunan = sablon.korunan(olaylar)     # kayıtlı kişilerin yüz imzaları kendiliğinden asla silinmez
            sablon.sakli_oku()                    # okunamıyorsa aşağıda silme yapılmasın
        except Exception:                          # noqa: BLE001  havuz okunamazsa hiçbir imzayı silme
            korunan = None
        sv = sf = 0
        with self.kilit:
            for o in self.olaylar:
                if o.get("kontrol") == "kayitsiz" and o["t"] < kayitsiz_sinir:
                    if o.get("klip"):                    # kayıtsız kişinin görüntüsü tutulmaz (düzeltme süresi doldu)
                        shutil.rmtree(KLASOR / "klip" / o["id"], ignore_errors=True)
                        o["klip"] = None
                        sv += 1
                    if o.get("resim"):
                        (KLASOR / "yuz" / Path(o["resim"]).name).unlink(missing_ok=True)
                        o["resim"] = None
                        sf += 1
                    (KLASOR / "imza" / f"{o['id']}.npy").unlink(missing_ok=True)
                if o.get("klip") and o["t"] < klip_sinir:
                    shutil.rmtree(KLASOR / "klip" / o["id"], ignore_errors=True)
                    o["klip"] = None
                    sv += 1
                if o["t"] < foto_sinir and o.get("resim"):
                    (KLASOR / "yuz" / Path(o["resim"]).name).unlink(missing_ok=True)
                    o["resim"] = None
                    sf += 1
                # Yüz imzası yalnızca tanımada kullanılıyorsa (şablon havuzunda) kalır. Diğerleri düzeltme süresi
                # (KAYITSIZ_SAAT; en az 48 sa, karantina 24 sa) boyunca işaretleme/yeni kişi ekleme için tutulur, sonra silinir.
                if korunan is not None and o["t"] < imza_sinir and o["id"] not in korunan:
                    (KLASOR / "imza" / f"{o['id']}.npy").unlink(missing_ok=True)
            sk = 0
            if korunan is not None:     # giriş kaydı satırı da 30 günde silinir; şablon örneği fotoğrafsız saklanır
                sakli = sablon.sakli_oku()
                once = dict(sakli)
                eski = [o for o in self.olaylar if o["t"] < kayit_sinir]
                for o in eski:
                    if o["id"] in korunan:
                        sakli[o["id"]] = {k: o.get(k) for k in sablon.ORNEK_ALANLARI}
                    else:
                        (KLASOR / "imza" / f"{o['id']}.npy").unlink(missing_ok=True)
                    if o.get("klip"):
                        shutil.rmtree(KLASOR / "klip" / o["id"], ignore_errors=True)
                    if o.get("resim"):
                        (KLASOR / "yuz" / Path(o["resim"]).name).unlink(missing_ok=True)
                for i in [i for i in sakli if i not in korunan]:      # şablondan çıktı: imzası da gider
                    (KLASOR / "imza" / f"{i}.npy").unlink(missing_ok=True)
                    del sakli[i]
                if sakli != once:
                    sablon.sakli_yaz(sakli)        # önce şablon bilgisi yazılır, sonra kayıt silinir
                if eski:
                    self.olaylar[:] = [o for o in self.olaylar if o["t"] >= kayit_sinir]
                    sk = len(eski)
            if sv or sf or sk:
                _yaz(OLAYLAR, self.olaylar)
            if korunan is not None:
                bilinen = {o["id"] for o in self.olaylar} | set(sakli)
                resimler = {Path(o["resim"]).name for o in self.olaylar if o.get("resim")}
        rapor = [f"{sk} giriş kaydı"] if sk else []
        try:
            if korunan is not None:
                n = saklama.yetimleri_sil(KLASOR, bilinen, resimler, simdi)
                rapor += [f"{n} sahipsiz dosya"] if n else []
            n = saklama.arsiv_buda(simdi)
            if n:
                rapor.append(f"{n} arşiv geçişinin fotoğrafı")
                birlestir.calistir()           # arşiv listesi ve tanıma önbelleği yenilensin
                galeri_sifirla()
            dosya, satir = saklama.kayitlari_buda(simdi)
            rapor += ([f"{dosya} günlük dosyası"] if dosya else []) + ([f"{satir} kayıt satırı"] if satir else [])
        except Exception as e:                     # noqa: BLE001
            self._gunluk(f"saklama hatası: {e!r}")
        if rapor:
            self._gunluk(f"saklama ({saklama.KAYIT_GUN} gün): silindi: " + ", ".join(rapor))
        return sv, sf

    def _isle(self):
        self._modeller()
        son_t, sayac, t_fps = 0.0, 0, time.time()
        while self._calis:
            with self.kare_kosul:
                self.kare_kosul.wait_for(lambda: self.son_kare_t > son_t, timeout=5)
                if self.son_kare_t <= son_t:
                    if self.izler and time.time() - son_t > 5:     # yayın durdu (mesai bitti): açık geçişleri kaydet
                        try:
                            self._takip(time.time() + 100, [])
                        except Exception as e:      # noqa: BLE001
                            self.durum["hata"] = repr(e)
                    continue
                img, son_t = self.son_kare, self.son_kare_t
            if self._kare_yasi(son_t) <= kapi.ESKI_KARE_SN:
                self._eski_bas = None
            elif self._eski_bas is None:
                self._eski_bas = time.time()
            try:
                if self.ana:
                    self._eski_klipleri_sil()
                _bas = time.perf_counter()
                kisiler = self.kare_isle(img, son_t)
                ms = (time.perf_counter() - _bas) * 1000
                s = self._istat
                s["kare"] += 1
                if kisiler:
                    s["izliyor"] += 1
                    s["ms_top"] += ms
                    s["ms_max"] = max(s["ms_max"], ms)
                    s["kisi_max"] = max(s["kisi_max"], len(kisiler))
                s["gecikme_max"] = max(s["gecikme_max"], time.time() - son_t)
                self._istat_yaz()
                sayac += 1
                if time.time() - t_fps > 2:
                    self.durum.update(fps=round(sayac / (time.time() - t_fps), 1),
                                      gecikme=round(time.time() - son_t, 2), kisi=len(kisiler))
                    sayac, t_fps = 0, time.time()
            except Exception as e:      # noqa: BLE001  (tek karelik hata akışı durdurmasın)
                self.durum["hata"] = repr(e)
                time.sleep(0.5)

    def _gunluk(self, mesaj):
        """data/log/canli_<gün>.log: dakikalık özet, bağlantı olayları, geçişler, kaçırılmış olabilecek izler."""
        try:
            yol = Path("data/log") / f"canli_{datetime.now():%Y-%m-%d}.log"
            yol.parent.mkdir(parents=True, exist_ok=True)
            with open(yol, "a", encoding="utf-8") as f:
                f.write(f"{datetime.now():%H:%M:%S} {'' if self.ana else '[' + self.kid + '] '}{mesaj}\n")
        except OSError:
            pass

    def _istat_sifirla(self):
        self._istat = {"kare": 0, "izliyor": 0, "ms_top": 0.0, "ms_max": 0.0, "kisi_max": 0, "gecikme_max": 0.0,
                       "yeni_iz": 0, "olay": 0, "kopma": 0, "imza": 0, "dusuk": 0, "pesinden": 0, "t": time.time()}

    def _istat_yaz(self):
        s = self._istat
        if time.time() - s["t"] < 60:
            return
        if s["izliyor"] or s["olay"] or s["kopma"]:          # boş dakikaları yazma
            self._gunluk(f"dakika: kare {s['kare']} (izliyor {s['izliyor']}), işlem ort "
                         f"{s['ms_top'] / max(s['izliyor'], 1):.0f} ms en uzun {s['ms_max']:.0f} ms, en çok {s['kisi_max']} kişi, "
                         f"yeni iz {s['yeni_iz']}, geçiş {s['olay']}, en büyük gecikme {s['gecikme_max']:.1f} sn, kopma {s['kopma']}, "
                         f"akış gerisi {self._akis['geri']:.1f} sn (en çok {self._akis['geri_max']:.1f}), "
                         f"okunan {self._akis['okunan'] / max(time.time() - s['t'], 1):.1f} fps, "
                         f"imza {s['imza']}, düşük güvenli eşleşme {s['dusuk']}, peşinden {s['pesinden']}")
        self._akis.update(geri_max=0.0, okunan=0)
        self._istat_sifirla()

    def _hareket_var(self, img, t):
        kucuk = cv2.cvtColor(cv2.resize(img, (160, 90), interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2GRAY).astype(np.float32)
        if self._arka is None:
            self._arka = kucuk
            return True
        var = float((np.abs(kucuk - self._arka) > 15).mean()) > HAREKET_ORAN
        cv2.accumulateWeighted(kucuk, self._arka, 0.1)       # yavaş ışık değişimine uyum
        if var:
            self._son_hareket = t
        return var

    _son_kisi = _son_tespit = 0.0

    def kare_isle(self, img, t):
        """Tek kare: kişi bul, takip et, çizgi geçişini yakala, yüz imzası topla, tanı, görüntüyü işaretle.
        Boşta (hareket yok, takip edilen kimse yok): kişi tespiti atlanır, görüntü yarım saniyede bir yenilenir."""
        if self.calisma == "izle":
            return self._yalniz_goruntu(img, t)
        self._galeri_tazele()
        if self._bekleyen:
            self._imza_topla()                       # önceki karelerde başlatılan imzalar
        aktif = any(t - iz["son_t"] <= IZ_KOPMA_SN for iz in self.izler)
        if not self._hareket_var(img, t) and not aktif and t - self._son_hareket > 2.0:
            self.durum["mod"] = "boşta"
            self._son_kisi = t                       # boştan uyanınca önce tam hızda aranır
            if self.izler:
                self._takip(t, [])               # bitmiş izlerin olaylarını kapat
            if t - self._son_bos < BOS_ARALIK_SN:
                return []
            self._son_bos = t
            kisiler = []
            ham = self._ciz(img, [], [])
            self.tampon.append((t, ham, {}))
            while self.tampon and t - self.tampon[0][0] > TAMPON_SN:
                self.tampon.popleft()
            return kisiler
        self.durum["mod"] = "izliyor"
        if not aktif and t - self._son_kisi > SEYREK_SONRA_SN and 0 <= t - self._son_tespit < SEYREK_ARALIK_SN:
            if self.izler:
                self._takip(t, [])
            self.tampon.append((t, self._ciz(img, [], []), {}))
            while self.tampon and t - self.tampon[0][0] > TAMPON_SN:
                self.tampon.popleft()
            return []
        kisiler = self._kisiler(img)
        self._son_tespit = t
        if kisiler:
            self._son_kisi = t
        izler = self._takip(t, kisiler)
        adaylar = []                                    # bu karede imzası çıkarılabilecek yüzler
        bos_isci = IMZA_ISCI - len(self._bekleyen)
        suren = {id(b[1]) for b in self._bekleyen}       # imzası hâlâ çıkarılan izler (iz başına aynı anda bir)
        for iz, k in zip(izler, kisiler):
            if bos_isci <= 0 or id(iz) in suren:
                continue
            if not (iz["gelen"] or iz.get("son_uzak")) or iz["olay"] and iz["olay"].get("kapandi"):      # çıkan kişi taranmaz
                continue
            if (k[3] - k[1]) < 90:                   # çok uzaktaki kişide yüz zaten küçük
                continue
            y = self._yuz(img, k, [o for o in kisiler if o is not k])
            if y is None:
                continue
            hiza, gen, yan, sk = y
            if gen < CANLI_MIN_GEN or yan > 0.45:
                continue
            puan = sk * min(gen / 60, 1.0) * (1 - yan)
            yuzler = iz.setdefault("yuzler", [])        # (puan, imza): en iyi MAX_IMZA yüz
            if len(yuzler) >= MAX_IMZA and puan <= yuzler[-1][0]:
                continue
            adaylar.append((len(yuzler), -puan, id(iz), iz, hiza, puan))
        # imza (ağır model) ayrı işçilerde, aynı anda IMZA_ISCI kişiye (kare imzayı
        # beklemez). En az yüzü toplanmış kişiye öncelik. Sonuç sonraki karede izine işlenir (_imza_topla).
        for _, _, _, iz, hiza, puan in sorted(adaylar, key=lambda a: a[:3])[:max(bos_isci, 0)]:
            self._bekleyen.append((self._imza_havuz.submit(self._imza, hiza), iz, hiza, puan))
        for iz in izler:
            self._tetik_kontrol(iz, t)
        ham = self._ciz(img, izler, kisiler)
        o = GOSTER_GEN / img.shape[1]
        self.tampon.append((t, ham, {iz["id"]: [round(v * o) for v in k] for iz, k in zip(izler, kisiler)}))
        while self.tampon and t - self.tampon[0][0] > TAMPON_SN:
            self.tampon.popleft()
        return kisiler

    def _yalniz_goruntu(self, img, t):
        """Çalışma "izle": kişi aranmaz, yüz işlenmez, geçiş kaydedilmez; görüntü (en çok 15 kare/sn) aynen aktarılır.
        Hareket yoksa tanıma yapan kameralar gibi boşta: görüntü yarım saniyede bir yenilenir."""
        bosta = not self._hareket_var(img, t) and t - self._son_hareket > 2.0
        self.durum["mod"] = "boşta" if bosta else "yalnız görüntü"
        if self.izler:                               # ayar değişmeden önce başlamış geçişler kaydedilip kapanır
            self._takip(t + 100, [])
            self.izler = []
        self._bekleyen = []
        self.tampon.clear()
        if t - self._son_bos < (BOS_ARALIK_SN if bosta else 1 / 15):
            return []
        self._son_bos = t
        ok, jpg = cv2.imencode(".jpg", cv2.resize(img, None, fx=GOSTER_GEN / img.shape[1], fy=GOSTER_GEN / img.shape[1],
                                                  interpolation=cv2.INTER_AREA), [cv2.IMWRITE_JPEG_QUALITY, 80])
        if ok:
            with self.goruntu_kosul:
                self.goruntu, self.goruntu_no = jpg.tobytes(), self.goruntu_no + 1
                self.goruntu_kosul.notify_all()
        return []

    def _ciz(self, img, izler, kisiler):
        o = GOSTER_GEN / img.shape[1]
        g = cv2.resize(img, None, fx=o, fy=o, interpolation=cv2.INTER_AREA)
        ham = cv2.imencode(".jpg", g, [cv2.IMWRITE_JPEG_QUALITY, 82])[1].tobytes()   # geçiş kaydı için işaretsiz kare
        (ax, ay), (bx, by) = self.cizgi
        cv2.line(g, (int(ax * o), int(ay * o)), (int(bx * o), int(by * o)), (60, 60, 255), 3, cv2.LINE_AA)
        boy = ((bx - ax) ** 2 + (by - ay) ** 2) ** 0.5
        if boy:                                      # giriş yönü: çizginin ortasından küçük ok
            s = 1 if _taraf(self._kamera_noktasi(), *self.cizgi) > 0 else -1
            mx, my = (ax + bx) / 2 * o, (ay + by) / 2 * o
            cv2.arrowedLine(g, (int(mx), int(my)), (int(mx - s * (by - ay) / boy * 40), int(my + s * (bx - ax) / boy * 40)),
                            (60, 60, 255), 3, cv2.LINE_AA, tipLength=0.35)
        for iz, k in zip(izler, kisiler):
            x0, y0, x1, y1 = [int(v * o) for v in k]
            oran = guven(iz["skor"]) if iz["isim"] else 0
            if oran >= ETIKET_MIN_GUVEN:                 # isim yalnız ihtimal yüksekse; yeşil: kesin, sarı: olası
                sev = seviye_gecis(iz["isim"], iz["skor"], iz.get("ikinci_skor"), len(iz["imzalar"]), (iz["olay"] or {}).get("golge"))
                renk, yazi = (142, 207, 62) if oran >= kapi.MIN_GUVEN else (76, 201, 242), f"{iz['isim']} %{oran} ({ {'guclu': 'güçlü', 'iyi': 'iyi', 'zayif': 'zayıf'}.get(sev, 'belirsiz')})"
                td = ((iz["olay"] or {}).get("tetik") or {}).get("durum")
                if td in ("gonderildi", "deneme"):
                    yazi += "  KAPI ACILDI" if td == "gonderildi" else "  KAPI (deneme)"
            elif iz["imzalar"]:
                renk, yazi = (76, 201, 242), "tanınmadı"
            else:
                renk, yazi = (180, 180, 180), "yüz yok"
            cv2.rectangle(g, (x0, y0), (x1, y1), renk, 2)
            (tw, th), _ = cv2.getTextSize(yazi, cv2.FONT_HERSHEY_SIMPLEX, 0.55, 1)
            cv2.rectangle(g, (x0, max(0, y0 - th - 8)), (x0 + tw + 8, y0), renk, -1)
            cv2.putText(g, yazi, (x0 + 4, y0 - 5), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (10, 10, 10), 1, cv2.LINE_AA)
            if iz["olay"]:
                cv2.circle(g, (int(iz["ayak"][0] * o), int(iz["ayak"][1] * o)), 6, (60, 60, 255), -1)
        ok, jpg = cv2.imencode(".jpg", g, [cv2.IMWRITE_JPEG_QUALITY, 78])
        if ok:
            with self.goruntu_kosul:
                self.goruntu, self.goruntu_no = jpg.tobytes(), self.goruntu_no + 1
                self.goruntu_kosul.notify_all()
        return ham
