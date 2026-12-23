"""Kamera kaynağı: RTSP/HTTP yayını, USB kamera, video dosyası ya da Luxriot EVO kaydedici.

Kaynak yazımı (.env KAMERA_KAYNAK ve arayüzdeki Cihazlar > Kamera ekle):
    rtsp://kullanici:sifre@192.168.1.20:554/stream1     IP kamera / kayıt cihazı (NVR)
    http://192.168.1.30:8081/video                       MJPEG yayını
    usb:0                                                bilgisayara takılı kamera (ilk kamera 0)
    luxriot:12                                           Luxriot EVO'daki kamera numarası (.env LUXRIOT_*)
    dosya:C:/video/deneme.mp4                            deneme için video, başa sarar (yalnız .env)
"""
import re
from urllib.parse import urlsplit

import ayarlar

_AG = ("rtsp", "rtsps", "http", "https")


def tur(kaynak):
    """'ag' | 'usb' | 'dosya' | 'luxriot'. Tanınmayan yazımda ValueError."""
    k = str(kaynak or "").strip()
    if re.fullmatch(r"luxriot:\d{1,9}", k):
        return "luxriot"
    if re.fullmatch(r"usb:\d{1,2}", k):
        return "usb"
    if k.startswith("dosya:") and len(k) > 6:
        return "dosya"
    try:
        p = urlsplit(k)
        if p.scheme.lower() in _AG and p.hostname and not re.search(r"\s", k) and len(k) <= 400:
            return "ag"
    except ValueError:
        pass
    raise ValueError("Kamera kaynağı geçersiz. Örnekler: rtsp://kullanici:sifre@192.168.1.20:554/stream1, usb:0, luxriot:12")


def dogrula(kaynak):
    """Arayüzden gelen kaynak. Video dosyası yalnız .env'den verilebilir (sunucudaki dosyalar arayüzden açılmasın)."""
    k = str(kaynak or "").strip()
    if tur(k) == "dosya":
        raise ValueError("Video dosyası yalnız .env KAMERA_KAYNAK ile verilebilir.")
    return k


def ana():
    k = ayarlar.al("KAMERA_KAYNAK").strip()
    if not k:
        raise ValueError(".env: KAMERA_KAYNAK boş (örnek: rtsp://kullanici:sifre@192.168.1.20:554/stream1 ya da usb:0)")
    tur(k)
    return k


def luxriot_no(kaynak):
    return kaynak.split(":", 1)[1] if tur(kaynak) == "luxriot" else ""


def goster(kaynak):
    """Ekranda ve günlükte görünen yazım: kullanıcı adı, şifre ve adresin sorgu kısmı gösterilmez."""
    t = tur(kaynak)
    if t == "luxriot":
        return "Luxriot " + luxriot_no(kaynak)
    if t == "usb":
        return "USB kamera " + kaynak.split(":")[1]
    if t == "dosya":
        return "video dosyası"
    p = urlsplit(kaynak)
    konak = p.netloc.rsplit("@", 1)[-1]
    return f"{p.scheme}://{konak}{p.path}"


def ac(kaynak, acma_sn=15, okuma_sn=5):
    """Kaynağı açar, cv2.VideoCapture döner. Açılamazsa ConnectionError (iletide adres ve şifre yer almaz)."""
    import cv2
    t = tur(kaynak)
    sureler = [cv2.CAP_PROP_OPEN_TIMEOUT_MSEC, int(acma_sn * 1000), cv2.CAP_PROP_READ_TIMEOUT_MSEC, int(okuma_sn * 1000)]
    if t == "luxriot":
        import uuid
        from arsiv import Arsiv
        a, jeton = Arsiv(), str(uuid.uuid4())
        a._acici().open(f"{a.url}/live/{luxriot_no(kaynak)}/addStreamToken?stream=mainStream&token={jeton}", timeout=acma_sn).read()
        cap = cv2.VideoCapture(f"{a.url}/retrieveLiveStreamByToken?token={jeton}", cv2.CAP_FFMPEG, sureler)
    elif t == "usb":
        no = int(kaynak.split(":")[1])
        cap = cv2.VideoCapture(no, cv2.CAP_DSHOW)
        if not cap.isOpened():
            cap = cv2.VideoCapture(no)
        cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*"MJPG"))
        cap.set(cv2.CAP_PROP_FRAME_WIDTH, 1920)
        cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 1080)
    elif t == "dosya":
        cap = cv2.VideoCapture(kaynak[6:])
    else:
        cap = cv2.VideoCapture(kaynak, cv2.CAP_FFMPEG, sureler)
    if not cap.isOpened():
        cap.release()
        raise ConnectionError("kamera görüntüsü açılamadı")
    return cap
