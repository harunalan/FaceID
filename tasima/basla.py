"""Sunucuda FaceID'yi başlatan ve ayakta tutan program ("FaceID" zamanlanmış görevi çalıştırır; KURULUM.cmd ile kurulur).

1) İlk açılışta guvenlik/aktarma.json'daki cihaz bilgilerini bu bilgisayarın Windows korumasıyla (DPAPI) şifreler ve dosyayı siler.
2) galeri.py'yi başlatır; kapanırsa ya da yanıt vermezse yeniden başlatır.
"""
import ctypes
import json
import subprocess
import sys
import time
import urllib.request
from ctypes import wintypes
from datetime import datetime
from pathlib import Path

KOK = Path(__file__).resolve().parent
LOG = KOK / "data" / "log"
AKTARMA = KOK / "guvenlik" / "aktarma.json"
SONUC = LOG / "kurulum_sonuc.json"


def yaz(m):
    with open(LOG / "basla.log", "a", encoding="utf-8") as f:
        f.write(f"{datetime.now():%Y-%m-%d %H:%M:%S} {m}\n")


def birlikte_kapan():
    """Bu program durursa galeri.py ve okuyucular da kapansın (arkada ikinci kopya kalmasın)."""
    class Temel(ctypes.Structure):
        _fields_ = [("a", ctypes.c_int64), ("b", ctypes.c_int64), ("bayrak", wintypes.DWORD), ("c", ctypes.c_size_t),
                    ("d", ctypes.c_size_t), ("e", wintypes.DWORD), ("f", ctypes.c_size_t), ("g", wintypes.DWORD), ("h", wintypes.DWORD)]

    class Genis(ctypes.Structure):
        _fields_ = [("temel", Temel), ("io", ctypes.c_uint64 * 6), ("m", ctypes.c_size_t * 4)]
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateJobObjectW.restype = k.GetCurrentProcess.restype = wintypes.HANDLE
    k.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    k.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    is_ = k.CreateJobObjectW(None, None)
    b = Genis()
    b.temel.bayrak = 0x2000                       # KILL_ON_JOB_CLOSE
    if not (k.SetInformationJobObject(is_, 9, ctypes.byref(b), ctypes.sizeof(b)) and k.AssignProcessToJobObject(is_, k.GetCurrentProcess())):
        yaz(f"uyarı: iş nesnesi kurulamadı ({ctypes.get_last_error()})")
    return is_


def uyutma():
    """FaceID çalıştığı sürece bilgisayar kendiliğinden uykuya geçmesin (Windows güç ayarı değişmez, ekran kapanabilir)."""
    if not ctypes.windll.kernel32.SetThreadExecutionState(0x80000001):      # CONTINUOUS | SYSTEM_REQUIRED
        yaz("uyarı: uyku engellenemedi")


def ulasim(kayit):
    """Cihazlara bağlanılabiliyor mu (yalnız ağ bağlantısı; giriş yapılmaz, komut gönderilmez)."""
    import socket
    from urllib.parse import urlparse
    s = kayit.get("sistem") or {}
    try:
        cihaz = json.loads((KOK / "data/cihazlar.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        cihaz = {}
    adlar = {c["id"]: c.get("ad", c["id"]) for c in cihaz.get("kameralar", []) + cihaz.get("kapilar", [])}
    import ayarlar
    hedef = []
    if s.get("RTSP_IP"):
        hedef.append((cihaz.get("ana_ad") or "Ana kamera", s["RTSP_IP"], s.get("RTSP_PORT") or 554))
    adresler = [("Luxriot sunucusu", s.get("LUXRIOT_URL"))]
    if ayarlar.al("KAPI_SISTEMI").strip().lower() == "http":
        adresler.append((ayarlar.al("KAPI_ADI"), ayarlar.al("KAPI_HTTP_URL")))
    adresler += [(adlar[k], b["url"]) for k, b in kayit.items() if k in adlar and b.get("url")]
    for ad, adres in adresler:
        if adres:
            u = urlparse(adres)
            hedef.append((ad, u.hostname, u.port or (443 if u.scheme == "https" else 80)))
    hedef += [(adlar[k], b["ip"], b.get("port") or (4370 if k[0] == "z" else 554)) for k, b in kayit.items() if k in adlar and b.get("ip")]
    sonuc = []
    for ad, ip, port in hedef:
        try:
            socket.create_connection((ip, int(port)), timeout=4).close()
            sonuc.append({"ad": ad, "tamam": True})
        except (OSError, ValueError):
            sonuc.append({"ad": ad, "tamam": False})
    return sonuc


def aktar():
    if not AKTARMA.exists():
        return
    import kamera_sifre
    try:
        kayit = json.loads(AKTARMA.read_text(encoding="utf-8"))
        for ad, bilgi in kayit.items():
            kamera_sifre.kaydet(ad, bilgi)        # yazar, geri okur, karşılaştırır
        AKTARMA.unlink()
        sonuc = {"tamam": True, "ulasim": ulasim(kayit)}
        yaz(f"cihaz bilgileri şifrelendi ({len(kayit)} kayıt), aktarma dosyası silindi")
    except Exception as e:                        # noqa: BLE001  kurulum ekranında gösterilir
        sonuc = {"tamam": False, "hata": f"{e.__class__.__name__}: {str(e)[:200]}"}
        yaz(f"cihaz bilgileri alınamadı: {e.__class__.__name__}")
    SONUC.write_text(json.dumps(sonuc, ensure_ascii=False), encoding="utf-8")


def saglikli(port):
    try:
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(f"http://127.0.0.1:{port}/api/saglik", timeout=8) as r:
            return r.status == 200
    except OSError:
        return False


def main():
    LOG.mkdir(parents=True, exist_ok=True)
    is_ = birlikte_kapan()                        # noqa: F841  tutamaç program boyunca açık kalmalı
    uyutma()
    aktar()
    import ayarlar
    port = ayarlar.tamsayi("FACEID_PORT")
    while True:
        hata = LOG / "galeri_hata.log"
        if hata.exists() and hata.stat().st_size:
            hata.replace(LOG / f"cokme_{datetime.now():%Y%m%d_%H%M%S}.log")
        with open(LOG / "galeri.log", "w", encoding="utf-8") as c, open(hata, "w", encoding="utf-8") as h:
            # normalin altı öncelik: bu bilgisayardaki diğer programlar işlemciyi önce alsın
            p = subprocess.Popen([sys.executable, "-X", "utf8", "galeri.py"], cwd=KOK, stdin=subprocess.DEVNULL, stdout=c, stderr=h,
                                 creationflags=subprocess.CREATE_NO_WINDOW | subprocess.BELOW_NORMAL_PRIORITY_CLASS)
            yaz(f"FaceID başlatıldı (işlem {p.pid})")
            bas, son_iyi = time.monotonic(), None
            while p.poll() is None:
                try:
                    p.wait(5 if son_iyi is None else 20)      # kapanırsa hemen fark edilir
                    break
                except subprocess.TimeoutExpired:
                    pass
                if saglikli(port):
                    son_iyi = time.monotonic()
                elif time.monotonic() - (son_iyi or bas) > (120 if son_iyi else 300):
                    yaz("yanıt vermiyor, kapatılıyor")
                    subprocess.run(["taskkill", "/PID", str(p.pid), "/T", "/F"], capture_output=True)
                    p.wait(30)
        yaz(f"FaceID kapandı (kod {p.returncode}), yeniden başlatılacak")
        time.sleep(3)


if __name__ == "__main__":
    main()
