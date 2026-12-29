"""Arayüzden kaydedilen bağlantı bilgileri, şifreli.

guvenlik/kamera_sifre.json: {anahtar: şifreli metin}. Bilgilerin TAMAMI (IP, kullanıcı adı, şifre, yayın adresi) şifrelenir.
  "sistem"    : Luxriot sunucusu ve ana kamera (.env'deki LUXRIOT_* / RTSP_* yerine geçer; ayarlar.guvenli_kaydet)
  kamera id'si: Cihazlar sayfasından eklenen kameranın RTSP bilgileri
Şifreleme Windows DPAPI: yalnız bu bilgisayarda, FaceID'yi çalıştıran Windows hesabıyla çözülebilir; dosya kopyalansa da
okunamaz (başka bilgisayara taşınınca bilgiler arayüzden yeniden yazılır). Şifre hiçbir yanıta ya da günlüğe yazılmaz.
"""
import base64
import ctypes
import json
import threading
from ctypes import wintypes
from pathlib import Path

DOSYA = Path(__file__).resolve().parent / "guvenlik" / "kamera_sifre.json"
_kilit = threading.Lock()


class _Blob(ctypes.Structure):
    _fields_ = [("n", wintypes.DWORD), ("p", ctypes.POINTER(ctypes.c_char))]


def _dpapi(ad, veri):
    kaynak = ctypes.create_string_buffer(veri, len(veri))
    g, c = _Blob(len(veri), ctypes.cast(kaynak, ctypes.POINTER(ctypes.c_char))), _Blob()
    f = getattr(ctypes.windll.crypt32, ad)
    f.argtypes = [ctypes.POINTER(_Blob), ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
                  wintypes.DWORD, ctypes.POINTER(_Blob)]
    if not f(ctypes.byref(g), None, None, None, None, 1, ctypes.byref(c)):      # 1: pencere açma
        raise ValueError("Kayıtlı bağlantı bilgileri bu bilgisayarda çözülemedi; bilgileri yeniden yazın.")
    try:
        return ctypes.string_at(c.p, c.n)
    finally:
        ctypes.windll.kernel32.LocalFree(ctypes.cast(c.p, ctypes.c_void_p))


def _oku():
    try:
        return json.loads(DOSYA.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}


def _yaz(d):
    DOSYA.parent.mkdir(exist_ok=True)
    g = DOSYA.with_suffix(".tmp")
    g.write_text(json.dumps(d, indent=1), encoding="utf-8")
    g.replace(DOSYA)


def kaydet(ad, bilgi):
    """bilgi: sözlük. Yazıldıktan sonra geri okunup doğrulanır."""
    s = base64.b64encode(_dpapi("CryptProtectData", json.dumps(bilgi, ensure_ascii=False).encode("utf-8"))).decode()
    with _kilit:
        d = _oku()
        d[ad] = s
        _yaz(d)
    if al(ad) != bilgi:
        raise ValueError("Bağlantı bilgileri kaydedilemedi.")


def al(ad):
    """Kayıtlı sözlük; kayıt yoksa None; çözülemiyorsa ValueError."""
    s = _oku().get(ad)
    return json.loads(_dpapi("CryptUnprotectData", base64.b64decode(s))) if s else None


def sil(kid):
    with _kilit:
        d = _oku()
        if d.pop(kid, None) is not None:
            _yaz(d)
