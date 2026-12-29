"""Kameradan doğrudan RTSP.

Ana kameranın bilgileri .env'den (RTSP_IP, RTSP_KULLANICI, RTSP_SIFRE, RTSP_PORT, RTSP_YOL); Cihazlar sayfasından eklenen
kameralarınki "ayar" ile verilir: (ip, port, kullanıcı, şifre, yol). Yol boşsa yaygın adresler denenir. Şifre hiçbir çıktıya/günlüğe yazılmaz.
Önce küçük bir DESCRIBE sorgusu yapılır: şifre yanlışsa İLK redde durulur (kamera hesabı kilitlenmesin), adres yanlışsa
sıradaki yaygın adres denenir. Görüntü TCP üzerinden alınır (UDP'de paket kaybı görüntüyü bozar).
"""
import hashlib
import os
import re
import socket
import threading
import time
from urllib.parse import quote

SECENEK = "rtsp_transport;tcp|fflags;nobuffer|flags;low_delay"      # yalnız RTSP açılırken verilir (diğer videoları etkilemesin)
os.environ.setdefault("OPENCV_FFMPEG_LOGLEVEL", "-8")     # ffmpeg iletisi şifreli adresi yazabilir: sustur
os.environ.setdefault("OPENCV_LOG_LEVEL", "SILENT")

import ayarlar  # noqa: E402

YOLLAR = [                                     # ana akış, markaya göre
    "/Streaming/Channels/101",                 # Hikvision / HiLook
    "/cam/realmonitor?channel=1&subtype=0",    # Dahua / Imou
    "/media/video1",                           # Uniview
    "/profile1/media.smp",                     # Hanwha / Samsung
    "/axis-media/media.amp",                   # Axis
    "/h264Preview_01_main",                    # Reolink
    "/live/ch00_0", "/stream1", "/live", "/11", "/live.sdp", "/live1s1.sdp", "/videoMain", "/video1", "/main",
    "/profile1", "/MediaInput/h264", "/0", "/",
]
PORTLAR = (554, 8554, 10554, 555, 5554)        # port yazılmadıysa sırayla: ilk açık olan kullanılır
ARAMA_SN = 40                                  # adres aramasının en uzun süresi
_ac_kilit = threading.Lock()
ACMA_MS, DONMA_MS = 6000, 2000                 # açılış / kare bekleme sınırı


class SifreHatasi(PermissionError):
    pass


def _ayar():
    ip = ayarlar.ipv4("RTSP_IP")
    k, s = ayarlar.al("RTSP_KULLANICI"), ayarlar.al("RTSP_SIFRE")
    if not k or not s:
        raise ValueError(".env: RTSP_KULLANICI ve RTSP_SIFRE dolu olmalı")
    return ip, int(ayarlar.al("RTSP_PORT") or 554), k, s, ayarlar.al("RTSP_YOL").strip()


def _sor(s, url, cseq, yetki=None):
    m = f"DESCRIBE {url} RTSP/1.0\r\nCSeq: {cseq}\r\nAccept: application/sdp\r\nUser-Agent: Player\r\n"
    s.sendall((m + (f"Authorization: {yetki}\r\n" if yetki else "") + "\r\n").encode())
    b = b""
    while b"\r\n\r\n" not in b:
        p = s.recv(4096)
        if not p:
            raise ConnectionError("kamera bağlantıyı kapattı")
        b += p
    bas, govde = b.split(b"\r\n\r\n", 1)
    bas = bas.decode("latin-1")
    u = re.search(r"(?im)^Content-Length:\s*(\d+)", bas)
    while u and len(govde) < int(u[1]):
        p = s.recv(4096)
        if not p:
            break
        govde += p
    return int(bas.split()[1]), bas, govde.decode("latin-1")


def _yetki(bas, url, k, s):
    d = re.search(r"(?im)^WWW-Authenticate:\s*Digest\s+(.*)$", bas)
    if not d:
        import base64
        return "Basic " + base64.b64encode(f"{k}:{s}".encode()).decode()
    a = dict(re.findall(r'(\w+)="?([^",\r]*)"?', d[1]))
    h = hashlib.sha256 if a.get("algorithm", "").upper().startswith("SHA-256") else hashlib.md5
    H = lambda x: h(x.encode()).hexdigest()                                      # noqa: E731
    h1, h2 = H(f"{k}:{a['realm']}:{s}"), H(f"DESCRIBE:{url}")
    y = f'Digest username="{k}", realm="{a["realm"]}", nonce="{a["nonce"]}", uri="{url}"'
    if "auth" in a.get("qop", "").split(","):
        cn = os.urandom(8).hex()
        r = H(f"{h1}:{a['nonce']}:00000001:{cn}:auth:{h2}")
        y += f', qop=auth, nc=00000001, cnonce="{cn}"'
    else:
        r = H(f"{h1}:{a['nonce']}:{h2}")
    if a.get("algorithm"):
        y += f', algorithm={a["algorithm"]}'
    return y + f', response="{r}"'


def _acik(ip, port, sn=2.5):
    try:
        socket.create_connection((ip, port), timeout=sn).close()
        return True
    except OSError:
        return False


def port_bul(ip):
    """Port yazılmadıysa: yaygın görüntü portlarından açık olanı. Hata iletisi kullanıcıya gösterilir."""
    from concurrent.futures import ThreadPoolExecutor
    bak = PORTLAR + (80, 443, 8000)
    with ThreadPoolExecutor(len(bak)) as h:
        acik = dict(zip(bak, h.map(lambda p: _acik(ip, p), bak)))
    port = next((p for p in PORTLAR if acik[p]), None)
    if port:
        return port
    if any(acik.values()):
        raise ConnectionError(f"{ip} adresindeki cihaz açık ama görüntü yayını (RTSP) kapalı. Kameranın kendi web sayfasında "
                              "RTSP açılmalı; ya da kamerayı “Luxriot'taki kameralar” listesinden seçin.")
    raise ConnectionError(f"{ip} adresinden yanıt yok. IP yanlış olabilir, kamera kapalı olabilir ya da bu bilgisayarın o ağa erişimi "
                          "yoktur. Kamera Luxriot'ta varsa “Luxriot'taki kameralar” listesinden seçin.")


def bul(yaz=lambda m: None, ayar=None):
    """Çalışan yolu bulur. Döner: (yol, codec)."""
    ip, port, k, s, yol0 = ayar or _ayar()
    son = time.monotonic() + ARAMA_SN
    for yol in ([yol0 if yol0.startswith("/") else "/" + yol0] if yol0 else YOLLAR):
        if time.monotonic() > son:
            break
        url = f"rtsp://{ip}:{port}{yol}"
        with socket.create_connection((ip, port), timeout=4) as so:
            so.settimeout(5)
            try:
                kod, bas, sdp = _sor(so, url, 1)
                if kod == 401:
                    kod, bas, sdp = _sor(so, url, 2, _yetki(bas, url, k, s))
                    if kod in (401, 403):
                        raise SifreHatasi(f"kamera kullanıcı adı/şifreyi kabul etmedi (yanıt {kod}); "
                                          "hesap kilitlenmesin diye başka deneme yapılmadı")
            except (ConnectionError, TimeoutError) as e:
                yaz(f"  {yol}: yanıt yok ({type(e).__name__})")
                continue
        c = re.search(r"(?im)^a=rtpmap:\d+\s+(H26[45]|JPEG|MP4V-ES)", sdp)
        yaz(f"  {yol}: yanıt {kod}" + (f", {c[1]}" if c else ""))
        if kod == 200 and c:
            return yol, c[1].upper()
    raise ConnectionError("RTSP kapısı açık ama bilinen adreslerin hiçbiri görüntü vermedi")


class Baglanti:
    """okuyucu._Baglanti ile aynı arayüz: oku() -> (kare, t), geri, canlida(), kapat()."""

    def __init__(self, cv2, yol, ayar=None):
        ip, port, k, s, _ = ayar or _ayar()
        with _ac_kilit:
            os.environ["OPENCV_FFMPEG_CAPTURE_OPTIONS"] = SECENEK
            try:
                self.cap = cv2.VideoCapture(f"rtsp://{quote(k, safe='')}:{quote(s, safe='')}@{ip}:{port}{yol}", cv2.CAP_FFMPEG,
                                            [cv2.CAP_PROP_OPEN_TIMEOUT_MSEC, ACMA_MS, cv2.CAP_PROP_READ_TIMEOUT_MSEC, DONMA_MS])
            finally:
                os.environ.pop("OPENCV_FFMPEG_CAPTURE_OPTIONS", None)
        if not self.cap.isOpened():
            raise ConnectionError("RTSP yayını açılamadı")
        self.cv2, self.bas, self.en_az, self.geri, self.ara = cv2, None, None, 0.0, []

    def oku(self):
        ok, kare = self.cap.read()
        if not ok:
            raise ConnectionError("RTSP yayını kesildi/dondu")
        t = time.time()
        pos = self.cap.get(self.cv2.CAP_PROP_POS_MSEC) / 1000
        if self.bas is None:
            self.bas = (t, pos)
        k = (t - self.bas[0]) - (pos - self.bas[1])
        self.en_az = k if self.en_az is None else min(self.en_az, k)
        self.geri = k - self.en_az
        self.ara = (self.ara + [t])[-12:]
        return kare, t

    def canlida(self):
        return len(self.ara) >= 12 and (self.ara[-1] - self.ara[0]) / 11 >= 0.03

    def kapat(self):
        self.cap.release()


def tek_kare(cv2, ayar):
    """Cihazlar sayfasındaki "Görüntüyü dene": (kare, bulunan yol). Hata iletisi kullanıcıya gösterilir."""
    ip, port = ayar[:2]
    try:
        yol, _ = bul(ayar=ayar)
    except SifreHatasi:
        raise SifreHatasi("Kamera kullanıcı adını ya da şifreyi kabul etmedi. Hesap kilitlenmesin diye tek deneme yapıldı; "
                          "bilgileri kontrol edip yeniden deneyin.") from None
    except TimeoutError:
        raise ConnectionError(f"{ip}:{port} yanıt vermiyor. IP adresini ve bu bilgisayarın kameraya ulaşabildiğini kontrol edin.") from None
    except ConnectionRefusedError:
        raise ConnectionError(f"{ip} adresinde {port} portu kapalı. Kamerada RTSP açık mı, port doğru mu?") from None
    except ConnectionError as e:
        raise ConnectionError(f"Kamera yayını bulunamadı: {e}. Kamera Luxriot'ta varsa listeden seçin; yoksa kameranın yayın adresini "
                              f"IP'nin arkasına ekleyin (ör. {ip}/yayin1).") from None
    except (OSError, ValueError, IndexError, KeyError) as e:
        raise ConnectionError(f"Kameraya bağlanılamadı ({ip}:{port}, {type(e).__name__}).") from None
    b = Baglanti(cv2, yol, ayar)
    try:
        return b.oku()[0], yol
    finally:
        b.kapat()
