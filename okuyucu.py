"""Kamera okuyucu, AYRI İŞLEM.

Neden: okuyucu ana işlemde (web, tanıma, galeri ile aynı Python kilidini paylaşarak) takıldığında gecikme kalıcı
birikir. Ayrı işlemde çözme hiçbir şeyi beklemez; ağ yayınında yine de geride kalınırsa YENİ bağlantı eskisi
açıkken hazırlanır, canlıya yetişince ona geçilir (kare kaybı yok).

Ana işlem (Okuyucu sınıfı) bu dosyayı ayrı python işlemi olarak başlatır. En yeni kare paylaşılan bellekte;
günlük/ölçüm satırları stdout'tan JSON. Ana işlem kapanırsa (stdin kapanır) okuyucu da kendiliğinden kapanır.
Kamera adresi ve şifresi komut satırında görünmez; okuyucu kayıttan kendisi okur.

Kaynak (.env FACEID_KAYNAK): Luxriot canlı yayını yalnız H.264'te veriyor; kamera H.265'e alınınca (ya da
Luxriot'un canlı yayın bileşeni takılınca) yayın 503 ile açılmıyor. "otomatik" (varsayılan) önce canlı yayını dener;
CANLI_DENEME kez üst üste açılamazsa ARŞİVDEN CANLIYA YAKIN okumaya geçer: arşivden "şu andan" itibaren kaydedilmiş
parça sık sık istenir, yeni kareler çözülür ve kayıt anlarına göre eşit aralıkla, sabit kısa bir gecikmeyle (ölçüm:
~0,3-0,6 sn) paylaşılan belleğe yazılır. Arşiv yolu H.264 ve H.265'te aynı çalışır. Arşiv modundayken CANLI_KONTROL_SN'de
bir canlı yayın denenir; açılırsa canlıya geri dönülür.
Bağlantı türü (Cihazlar sayfası; kamera başına): "luxriot" yukarıdaki gibi; "rtsp" yalnız kameradan, Luxriot'a hiç
bağlanılmaz, kesilince RTSP yeniden denenir; "hibrit": kamera doğrudan RTSP ile okunur (rtsp.py); 2 sn kare gelmezse Luxriot arşivine geçilir, RTSP
RTSP_KONTROL_SN'de bir arkada denenir ve hazır olunca dönülür. Şifre reddedilirse ana işleme bildirilir ve ayar değişene kadar bir daha denenmez (hesap kilitlenmesin).

    py okuyucu.py <luxriot_kamera ya da ""> <paylasilan_bellek_adi> [kamera_id] [1 = RTSP şifresi reddedilmişti]
"""
import json
import os
import subprocess
import sys
import threading
import time
from multiprocessing import shared_memory
from pathlib import Path

import numpy as np

import kamera

GEN, YUK_MAX = 1920, 1440                 # kareler 1920 genişliğe getirilir; yükseklik en çok 1440
BASLIK = 8                                # int64/float64: sıra, genişlik, yükseklik, çekim anı, geri, okunan, boş, boş
BOYUT = BASLIK * 8 + GEN * YUK_MAX * 3
GECIS_SN = 0.5                            # bu kadar geride kalınca yeni bağlantı hazırlanır
GECIS_ARA_SN = 20.0                       # iki geçiş arasında en az
DONMA_SN = 5.0                            # bu kadar kare gelmezse bağlantı yenilenir
CANLI_DENEME = 2                          # otomatik: canlı yayın bu kadar kez üst üste açılamazsa arşive geçilir
RTSP_KONTROL_SN = 15.0                    # yedekteyken (Luxriot kaydı) RTSP bu aralıkla yeniden denenir
CANLI_KONTROL_SN = 300.0                  # arşiv modunda canlı yayın bu aralıkla yeniden denenir
ARSIV_YOKLAMA_SN = 0.25                   # arşivden yeni kayıt isteme aralığı
GECIKME_MIN, GECIKME_MAX = 0.3, 2.0       # arşiv modunda kareler kayıt anından bu aralıkta sabit gecikmeyle verilir


# ---------------------------------------------------------------- ana işlem tarafı
class Okuyucu:
    """Ana işlemden kullanılır: başlat(), kare(son_sira) -> (sira, kare, cekim_t, geri) | None, mesajlar(), durdur()."""

    def __init__(self, luxriot, ad, kid="ana"):
        self.luxriot, self.ad, self.kid = str(luxriot or ""), ad, kid
        self.sifre_red = False                   # RTSP şifresi reddedildi: yeniden başlatılan okuyucu da denemesin
        self.shm = shared_memory.SharedMemory(name=ad, create=True, size=BOYUT)
        self.bas = np.ndarray((BASLIK,), np.float64, self.shm.buf, 0)
        self.bas[:] = 0
        self.p = None
        self._mesaj = []
        self._kilit = threading.Lock()

    def baslat(self):
        kok = Path(__file__).resolve().parent
        self.p = subprocess.Popen([sys.executable, str(kok / "okuyucu.py"), self.luxriot, self.shm.name,
                                   self.kid, "1" if self.sifre_red else "0"],
                                  cwd=str(kok), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        threading.Thread(target=self._dinle, args=(self.p,), daemon=True, name="okuyucu-dinle").start()

    def _dinle(self, p):
        for satir in p.stdout:
            try:
                m = json.loads(satir)
            except ValueError:
                continue
            with self._kilit:
                self._mesaj.append(m)

    def mesajlar(self):
        with self._kilit:
            m, self._mesaj = self._mesaj, []
        return m

    def calisiyor(self):
        return self.p is not None and self.p.poll() is None

    def kare(self, son_sira):
        """Yeni kare varsa kopyası. Yazıcı yazarken sıra tektir (seqlock): tutarsız kopya atılır."""
        for _ in range(3):
            s1 = int(self.bas[0])
            if s1 == son_sira or s1 % 2:
                if s1 % 2:
                    time.sleep(0.002)
                    continue
                return None
            w, h, t, geri = int(self.bas[1]), int(self.bas[2]), float(self.bas[3]), float(self.bas[4])
            img = np.ndarray((h, w, 3), np.uint8, self.shm.buf, BASLIK * 8).copy()
            if int(self.bas[0]) == s1:
                return s1, img, t, geri
        return None

    def okunan(self):
        return int(self.bas[5])

    def durdur(self):
        if self.p is not None:
            try:
                self.p.stdin.close()             # okuyucu stdin kapanınca kendiliğinden çıkar
                self.p.wait(3)
            except Exception:                    # noqa: BLE001
                pass
            if self.p.poll() is None:
                self.p.kill()
            self.p = None

    def kapat(self):
        self.durdur()
        try:
            self.shm.close()
            self.shm.unlink()
        except Exception:                        # noqa: BLE001
            pass


# ---------------------------------------------------------------- okuyucu işlem tarafı
def _yaz(**m):
    try:
        sys.stdout.write(json.dumps(m, ensure_ascii=False) + "\n")
        sys.stdout.flush()
    except (OSError, ValueError):
        sys.exit(0)                               # ana işlem kapandı


class _Baglanti:
    """Tek bir kamera bağlantısı. RTSP ve Luxriot'ta akış zamanı ile duvar saatini karşılaştırıp 'geri'yi ölçer;
    USB ve MJPEG'de güvenilir akış zamanı olmadığından ölçülmez (0)."""

    def __init__(self, cv2, kaynak):
        self.kaynak, self.tur = kaynak, kamera.tur(kaynak)
        self.cap = kamera.ac(kaynak, okuma_sn=DONMA_SN)
        self.olc = self.tur == "luxriot" or kaynak.lower().startswith("rtsp")
        self.cv2 = cv2
        self.bas, self.en_az, self.geri, self.ara = None, None, 0.0, []
        self.son_pos = None

    def oku(self):
        ok, kare = self.cap.read()
        if not ok and self.tur == "dosya":       # deneme videosu: başa sar
            self.cap.set(self.cv2.CAP_PROP_POS_FRAMES, 0)
            self.bas = None
            ok, kare = self.cap.read()
        if not ok:
            raise ConnectionError("yayın kesildi")
        simdi = time.time()
        pos = self.cap.get(self.cv2.CAP_PROP_POS_MSEC) / 1000
        if self.tur == "dosya":                  # video kendi hızında oynar
            if self.bas is None:
                self.bas = (simdi, pos)
            bekle = self.bas[0] + pos - self.bas[1] - simdi
            if bekle > 0:
                time.sleep(min(bekle, 1))
                simdi = time.time()
        elif self.olc and pos > 0 and pos != self.son_pos:
            if self.bas is None or pos < (self.son_pos or 0):      # ilk kare ya da kamera saatini sıfırladı
                self.bas, self.en_az, self.geri = (simdi, pos), None, 0.0
            else:
                k = (simdi - self.bas[0]) - (pos - self.bas[1])
                self.en_az = k if self.en_az is None else min(self.en_az, k)
                self.geri = k - self.en_az
        self.son_pos = pos
        self.ara.append(simdi)
        del self.ara[:-12]
        return kare, simdi

    def canlida(self):
        """Yeni bağlantının ilk anda biriken kareleri tükendi mi (kareler artık gerçek hızda geliyor)?"""
        return len(self.ara) >= 12 and (self.ara[-1] - self.ara[0]) / 11 >= 0.03

    def kapat(self):
        try:
            self.cap.release()
        except Exception:                        # noqa: BLE001
            pass


class _Arsivden:
    """Arşivden canlıya yakın okuma. Bir iş parçacığı arşivi yoklar ve yeni kareleri (kayıt anı, kare) kuyruğa koyar;
    oku() kareleri kayıt anlarına göre eşit aralıkla, sabit gecikmeyle verir (tanıma ve takip kare aralığına duyarlı)."""

    def __init__(self, cv2, arsiv, luxriot, bitti):
        import collections
        import os
        import tempfile
        self.cv2, self.arsiv, self.luxriot, self.bitti = cv2, arsiv, luxriot, bitti
        self.kuyruk, self.kosul = collections.deque(), threading.Condition()
        self.son_ts = time.time() - 0.3          # bu andan (sn, kayıt zamanı) sonraki kareler istenir
        self.gecikmeler = collections.deque(maxlen=40)   # yoklama başına: en yeni kare çözüldüğünde ne kadar eskiydi
        self.gecikme = 0.6
        self.hata = None
        self.son_veri = time.time()
        self.geri = 0.0
        fd, self.gecici = tempfile.mkstemp(prefix="faceid_arsiv_", suffix=".mp4")
        os.close(fd)
        self._acici = arsiv._acici()
        self.t = threading.Thread(target=self._yokla, daemon=True, name="arsiv-yokla")
        self.t.start()

    def _parca(self, utcms):
        import urllib.error
        try:
            r = self._acici.open(f"{self.arsiv.url}/archive/{self.luxriot}/stream?time={utcms}&streamType=mainStream",
                                 timeout=10)
            govde = r.read()
            return govde, int(r.headers["X-Stream-Start-Time"])
        except urllib.error.HTTPError as e:
            if e.code == 500:                    # o anda henüz kayıt yok
                return None
            raise

    def _coz(self, utcms):
        """utcms'den başlayan arşiv parçasındaki, elimizdeki son kareden YENİ kareler: [(kayıt anı, kare)]."""
        p = self._parca(utcms)
        if not p:
            return []
        govde, bas_ms = p
        with open(self.gecici, "wb") as f:
            f.write(govde)
        cap = self.cv2.VideoCapture(self.gecici, self.cv2.CAP_FFMPEG)
        yeni = []
        while cap.grab():                         # eski kareler yalnız çözülür (renk dönüşümü yok), yeniler alınır
            ts = bas_ms / 1000 + cap.get(self.cv2.CAP_PROP_POS_MSEC) / 1000
            if ts > self.son_ts + 0.001:
                ok, kare = cap.retrieve()
                if ok:
                    yeni.append((ts, kare))
        cap.release()
        return yeni

    def _yokla(self):
        # Luxriot bir istekte istenen anın anahtar kare grubunu (~2 sn) verir. Önce son karemizin hemen sonrası istenir
        # (kare kaçmasın); o grup bitmişse ve yeni kare yoksa "şu an"ın grubu istenir (en yeni kayıt).
        while not self.bitti.is_set() and self.hata is None:
            t0 = time.time()
            try:
                yeni = self._coz(int(self.son_ts * 1000) + 1)
                if not yeni:
                    yeni = self._coz(int((time.time() - 0.3) * 1000))
                if yeni:
                    self.son_ts = yeni[-1][0]
                    self.son_veri = time.time()
                    self.gecikmeler.append(time.time() - self.son_ts)
                    g = sorted(self.gecikmeler)
                    # en yeni karenin geliş gecikmesinin %90'ı + bir yoklama payı: kareler takılmadan, eşit aralıkla akar
                    self.gecikme = min(GECIKME_MAX, max(GECIKME_MIN, g[int(0.9 * (len(g) - 1))] + ARSIV_YOKLAMA_SN))
                    with self.kosul:
                        self.kuyruk.extend(yeni)
                        while len(self.kuyruk) > 200:
                            self.kuyruk.popleft()
                        self.kosul.notify()
                if time.time() - self.son_veri > DONMA_SN:
                    raise ConnectionError("arşivde yeni kayıt yok")
            except Exception as e:               # noqa: BLE001
                self.hata = e
                with self.kosul:
                    self.kosul.notify()
                break
            kalan = ARSIV_YOKLAMA_SN - (time.time() - t0)
            if kalan > 0:
                self.bitti.wait(kalan)

    def oku(self):
        """Sıradaki kare, zamanı gelince: (kare, kayıt anı). Geride kalınırsa eski kareler atlanır."""
        with self.kosul:
            while True:
                if self.hata is not None:
                    raise ConnectionError(f"arşiv okuma: {self.hata!r}")
                if self.bitti.is_set():
                    raise ConnectionError("kapanıyor")
                if self.kuyruk:
                    ts, kare = self.kuyruk[0]
                    simdi = time.time()
                    if simdi - ts > self.gecikme + 1.0 and len(self.kuyruk) > 1:
                        self.kuyruk.popleft()    # çok geride: yetiş
                        continue
                    bekle = ts + self.gecikme - simdi
                    if bekle <= 0:
                        self.kuyruk.popleft()
                        self.geri = max(0.0, simdi - ts)
                        return kare, ts
                    self.kosul.wait(min(bekle, 0.1))
                else:
                    self.kosul.wait(0.2)
                    if time.time() - self.son_veri > DONMA_SN + 1:
                        raise ConnectionError("arşivde yeni kayıt yok")

    def kapat(self):
        self.hata = self.hata or ConnectionError("kapatıldı")
        self.t.join(timeout=12)
        try:
            Path(self.gecici).unlink()
        except OSError:
            pass


_RTSP = {"yol": None, "hazir": None, "kapali": False, "ayar": None}   # ayar None: ana kamera (.env); kapali: şifre reddedildi, bir daha denenmez (hesap kilitlenmesin)

_KAYNAK_AD = {"rtsp": "RTSP", "adres": "doğrudan"}


def _baglan(cv2, arsiv, luxriot, kaynak):
    """Birincil kaynak: rtsp ise kameradan doğrudan, adres ise .env KAMERA_KAYNAK, değilse Luxriot canlı yayını."""
    if kaynak == "adres":
        return _Baglanti(cv2, kamera.ana())
    if kaynak != "rtsp":
        return _Baglanti(cv2, f"luxriot:{luxriot}")
    import rtsp
    if _RTSP["hazir"] is not None:               # yedekteyken arkada hazırlanan bağlantı
        b, _RTSP["hazir"] = _RTSP["hazir"], None
        return b
    if _RTSP["kapali"]:
        raise ConnectionError("RTSP şifresi reddedilmişti")
    try:
        if _RTSP["yol"] is None:
            _RTSP["yol"], codec = rtsp.bul(ayar=_RTSP["ayar"])
            _yaz(tur="gunluk", metin=f"RTSP adresi bulundu: {_RTSP['yol']} ({codec})")
        try:
            return rtsp.Baglanti(cv2, _RTSP["yol"], _RTSP["ayar"])
        except ConnectionError:
            _RTSP["yol"] = None                  # şifre/adres değişmiş olabilir: sonraki deneme önce tek sorguyla yoklasın
            raise
    except rtsp.SifreHatasi as e:
        _RTSP["kapali"] = True
        _yaz(tur="sifre")
        _yaz(tur="gunluk", metin=f"RTSP: {e}")
        raise ConnectionError(str(e)) from None
    except (OSError, ValueError) as e:
        raise ConnectionError(f"RTSP: {e}") from None


def _canli_aciliyor_mu(cv2, arsiv, luxriot, kaynak="otomatik"):
    try:
        b = _baglan(cv2, arsiv, luxriot, kaynak)
        if kaynak == "rtsp":                     # bağlantıyı kapatma: canlıya yetişince ona doğrudan geçilir
            t0 = time.time()
            while not b.canlida():
                b.oku()
                if time.time() - t0 > 10:
                    raise TimeoutError
            _RTSP["hazir"] = b
        else:
            b.kapat()
        return True
    except Exception:                            # noqa: BLE001
        return False


def _arsivden_calis(cv2, arsiv, luxriot, bitti, yaz, kaynak):
    """Arşiv modu. Döner: "canli" (canlı yayın açıldı, ona dön) | None (kapanıyor). Hata olursa yükseltir."""
    a = _Arsivden(cv2, arsiv, luxriot, bitti)
    _yaz(tur="kaynak", ad="Luxriot kaydı")
    _yaz(tur="gunluk", metin="kamera görüntüsü ARŞİVDEN alınıyor (canlıya yakın; " + ("RTSP kesildi)" if kaynak == "rtsp" else "canlı yayın açılmıyor, ör. H.265)"))
    son_kontrol, kontrol, ilk = time.time(), None, True
    sonuc = {}
    try:
        while not bitti.is_set():
            kare, ts = a.oku()
            if ilk:
                _yaz(tur="gunluk", metin=f"arşivden ilk kare: {a.geri:.2f} sn geride (hedef gecikme {a.gecikme:.2f} sn)")
                ilk = False
            yaz(kare, ts, a.geri)
            if kaynak in ("otomatik", "rtsp"):
                if kontrol is None and time.time() - son_kontrol > (RTSP_KONTROL_SN if kaynak == "rtsp" else CANLI_KONTROL_SN):
                    son_kontrol = time.time()
                    kontrol = threading.Thread(target=lambda: sonuc.__setitem__("ok", _canli_aciliyor_mu(cv2, arsiv, luxriot, kaynak)),
                                               daemon=True)
                    kontrol.start()
                if kontrol is not None and not kontrol.is_alive():
                    kontrol = None
                    if sonuc.pop("ok", False):
                        _yaz(tur="gunluk", metin="canlı yayın yeniden açılıyor: arşivden canlıya dönülüyor")
                        return "canli"
        return None
    finally:
        a.kapat()


def _calis(luxriot, shm_adi, kid="ana", sifre_red=False):
    import ctypes
    import cv2
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import ayarlar
    import cihazlar
    tur = (cihazlar.kamera_bul(kid) or {}).get("kaynak") or "luxriot"      # rtsp | luxriot | hibrit (Cihazlar sayfası)
    kaynak = (ayarlar.al("FACEID_KAYNAK") or "otomatik").strip().lower()
    if kaynak not in ("otomatik", "canli", "arsiv"):
        kaynak = "otomatik"
    _RTSP["kapali"] = sifre_red
    ag_yayini = tur != "adres" or kamera.tur(kamera.ana()) in ("ag", "luxriot")      # aynı anda ikinci bağlantı açılabilir
    if tur == "adres":
        kaynak = "adres"
    elif tur != "luxriot":
        kaynak = "rtsp"
        try:
            _RTSP["ayar"] = cihazlar.rtsp_ayari(kid)
        except (ValueError, OSError) as e:
            _RTSP["kapali"] = True
            _yaz(tur="sifre")
            _yaz(tur="gunluk", metin=f"RTSP: {e}")
    yedek = tur in ("luxriot", "hibrit")                         # yalnız RTSP seçiliyse Luxriot'a hiç bağlanılmaz
    cv2.setNumThreads(2)
    try:                                          # ortak sunucuda yayın çözme geride kalmasın
        ctypes.windll.kernel32.SetPriorityClass(ctypes.windll.kernel32.GetCurrentProcess(), 0x00008000)  # ABOVE_NORMAL
    except Exception:                            # noqa: BLE001
        pass
    shm = shared_memory.SharedMemory(name=shm_adi)
    bas = np.ndarray((BASLIK,), np.float64, shm.buf, 0)
    tampon = np.ndarray((GEN * YUK_MAX * 3,), np.uint8, shm.buf, BASLIK * 8)
    bitti = threading.Event()
    threading.Thread(target=lambda: (sys.stdin.read(), bitti.set()), daemon=True).start()   # ana işlem kapanınca
    try:
        arsiv = Arsiv(kamera=luxriot) if yedek else None
    except ValueError as e:                       # Luxriot sunucusu silinmiş: hibrit kamera yalnız RTSP ile sürer
        if tur == "luxriot":
            raise
        arsiv, yedek = None, False
        _yaz(tur="gunluk", metin=f"yedek yok: {e}")
    sira, okunan = int(bas[0]) + (int(bas[0]) % 2), 0
    yeni, yeni_hata, son_gecis = None, [], 0.0
    acilamadi = 0                                # canlı yayın üst üste kaç kez açılamadı
    arsiv_modu = tur == "luxriot" and kaynak == "arsiv"

    def yaz(kare, t, geri):
        nonlocal sira, okunan
        if kare.shape[1] != GEN:
            o = GEN / kare.shape[1]
            kare = cv2.resize(kare, (GEN, round(kare.shape[0] * o)), interpolation=cv2.INTER_AREA)
        h = min(kare.shape[0], YUK_MAX)
        sira += 1                                 # tek: yazılıyor
        bas[0] = sira
        tampon[: h * GEN * 3] = kare[:h].reshape(-1)
        bas[1], bas[2], bas[3], bas[4] = GEN, h, t, geri
        okunan += 1
        bas[5] = okunan
        sira += 1                                 # çift: hazır
        bas[0] = sira

    def hazirla():                               # yeni bağlantıyı aç ve biriken karelerini tüket (eskisi çalışırken)
        nonlocal yeni
        try:
            b = _baglan(cv2, arsiv, luxriot, kaynak)
            t0 = time.time()
            while not bitti.is_set() and not b.canlida():
                b.oku()
                if time.time() - t0 > 15:
                    raise TimeoutError("yeni bağlantı canlıya yetişemedi")
            yeni = b
        except Exception as e:                   # noqa: BLE001
            yeni_hata.append(repr(e))

    while not bitti.is_set():
        if arsiv_modu:
            try:
                if _arsivden_calis(cv2, arsiv, luxriot, bitti, yaz, kaynak) == "canli":
                    arsiv_modu, acilamadi = False, 0
            except Exception as e:               # noqa: BLE001
                if bitti.is_set():
                    break
                _yaz(tur="gunluk", metin=f"arşivden okuma koptu, yeniden deneniyor: {e!r}")
                _yaz(tur="kopma")
                time.sleep(3)
                if kaynak == "rtsp":              # yedek de çalışmıyor: 15 sn beklemeden doğrudan kamerayı dene
                    arsiv_modu = False
            continue
        try:
            try:
                b = _baglan(cv2, arsiv, luxriot, kaynak)
            except OSError as e:              # Luxriot'un 503 yanıtı (HTTPError) dahil
                acilamadi += 1
                if kaynak == "rtsp" and yedek:
                    _yaz(tur="gunluk", metin=f"{e}; yedeğe (Luxriot kaydı) geçiliyor")
                    arsiv_modu = True
                    continue
                if kaynak == "otomatik" and acilamadi >= CANLI_DENEME:
                    _yaz(tur="gunluk", metin=f"canlı yayın {acilamadi} kez açılamadı: arşivden canlıya yakın okumaya geçiliyor")
                    arsiv_modu = True
                    continue
                raise
            acilamadi = 0
            _yaz(tur="gunluk", metin=f"kamera yayınına bağlanıldı ({_KAYNAK_AD.get(kaynak, 'Luxriot canlı')})")
            _yaz(tur="kaynak", ad=_KAYNAK_AD.get(kaynak, "Luxriot canlı"))
            hazirlik = None
            while not bitti.is_set():
                if yeni is not None:              # kesintisiz geçiş
                    eski_geri = b.geri
                    b.kapat()
                    b, yeni, hazirlik = yeni, None, None
                    _yaz(tur="gunluk", metin=f"akış {eski_geri:.1f} sn gerideydi: yeni bağlantıya kesintisiz geçildi")
                if yeni_hata:
                    _yaz(tur="gunluk", metin="yeni bağlantı hazırlanamadı: " + yeni_hata.pop())
                    hazirlik = None
                kare, t = b.oku()
                if ag_yayini and b.geri > GECIS_SN and hazirlik is None and time.time() - son_gecis > GECIS_ARA_SN:
                    son_gecis = time.time()
                    hazirlik = threading.Thread(target=hazirla, daemon=True)
                    hazirlik.start()
                yaz(kare, t, b.geri)
            b.kapat()
        except Exception as e:                   # noqa: BLE001
            if yeni is not None:
                yeni.kapat()
                yeni = None
            if bitti.is_set():
                break
            _yaz(tur="gunluk", metin=f"yayın koptu/dondu, yeniden bağlanılıyor: {e!r}")
            _yaz(tur="kopma")
            _RTSP["yol"] = None                   # yeniden bağlanırken önce tek yetki sorgusu: şifre değiştiyse tek redde durulsun
            if kaynak == "rtsp" and yedek:        # beklemeden yedeğe geç; RTSP arkada yeniden denenir
                arsiv_modu = True
            else:
                bitti.wait(min(15, 3 * max(1, acilamadi)))
    shm.close()


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")      # yoksa Türkçe iletiler cp1254 yazılıp ana işlemde atılıyordu
    _calis(sys.argv[1], sys.argv[2], sys.argv[3] if len(sys.argv) > 3 else "ana", sys.argv[4:5] == ["1"])
