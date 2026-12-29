"""Kamera kaydını (Luxriot arşivi) arayüzde izletir.

Sunucu arşivden video parçalarını çeker (arsiv.Arsiv, .env'deki giriş bilgileriyle), çözer ve
istenen hızda (0.5x-16x) MJPEG olarak tarayıcıya akıtır. Her izleme bir "oturum"dur; arayüz
oturumun o anki zamanını /api/arsiv/konum ile okur (saat göstergesi, duraklatma, ileri/geri sarma).
Hiçbir şey diske kalıcı yazılmaz (parça geçici dosyada çözülür ve silinir).
"""
import os
import queue
import tempfile
import threading
import time
from datetime import datetime
from pathlib import Path

import cv2

from arsiv import Arsiv

GENISLIK = 1280
MAX_FPS = 25            # tarayıcıya en fazla bu kadar kare/sn gönderilir (hızlı sarmada kare atlanır)
_oturumlar = {}         # oturum -> {"ms": şu anki kare zamanı, "nesil": int, "durum": str}
_kilit = threading.Lock()


def baglanti_yenile():
    """Luxriot bilgileri değişti: her izleme zaten güncel bilgilerle bağlanır (galeri.py çağırır)."""


def konum(oturum):
    with _kilit:
        return dict(_oturumlar.get(oturum) or {"ms": None, "durum": "yok"})


def _indirici(t_ms, kuyruk, dur, kamera=None):
    """Arka planda sıradaki parçaları indirir (oynatmadan ~10 kat hızlı, en fazla 3 parça önde)."""
    t = t_ms

    def koy(x):
        while not dur.is_set():
            try:
                kuyruk.put(x, timeout=1)
                return
            except queue.Full:
                pass
    try:
        a = Arsiv(kamera=kamera)
        acici = a._acici()
        while not dur.is_set():
            p = a.parca(acici, t, kamera)
            if p is None or p[2] <= t:
                s = a.sonraki_kare(acici, t, kamera)
                if s is None or s <= t:
                    koy(("son", None))
                    return
                koy(("atla", s))
                t = s
                continue
            koy(("parca", p))
            t = p[2] + 1
    except Exception as e:            # bağlantı hatası
        koy(("hata", str(e)))


def _yaz(wfile, kare, ms, hiz, not_=None):
    h, w = kare.shape[:2]
    if w != GENISLIK:
        kare = cv2.resize(kare, (GENISLIK, int(h * GENISLIK / w)), interpolation=cv2.INTER_AREA)
    yazi = datetime.fromtimestamp(ms / 1000).strftime("%d.%m.%Y %H:%M:%S") + (f"  {hiz:g}x" if hiz != 1 else "")
    if not_:
        yazi += "  " + not_
    cv2.putText(kare, yazi, (14, 34), cv2.FONT_HERSHEY_SIMPLEX, 0.9, (0, 0, 0), 5, cv2.LINE_AA)
    cv2.putText(kare, yazi, (14, 34), cv2.FONT_HERSHEY_SIMPLEX, 0.9, (255, 255, 255), 2, cv2.LINE_AA)
    jpg = cv2.imencode(".jpg", kare, [cv2.IMWRITE_JPEG_QUALITY, 80])[1].tobytes()
    wfile.write(b"--kare\r\nContent-Type: image/jpeg\r\nContent-Length: " + str(len(jpg)).encode()
                + b"\r\n\r\n" + jpg + b"\r\n")
    wfile.flush()


def akis(wfile, oturum, t_ms, hiz=1.0, tek=False, kamera=None):
    """kamera: Luxriot kamera numarası (verilmezse ana kamera). t_ms anından başlayarak `hiz` hızında oynatır. tek=True: sadece o anın tek karesi (duraklatılmış görünüm).
    Aynı oturumla yeni bir istek gelirse eskisi kendiliğinden biter."""
    hiz = min(max(float(hiz), 0.25), 16.0)
    with _kilit:
        nesil = (_oturumlar.get(oturum) or {}).get("nesil", 0) + 1
        _oturumlar[oturum] = {"ms": t_ms, "nesil": nesil, "durum": "yükleniyor"}
        while len(_oturumlar) > 20:                      # eski oturumları unut
            _oturumlar.pop(next(iter(_oturumlar)))

    def gecerli():
        with _kilit:
            return _oturumlar.get(oturum, {}).get("nesil") == nesil

    def isaretle(**k):
        with _kilit:
            if _oturumlar.get(oturum, {}).get("nesil") == nesil:
                _oturumlar[oturum].update(k)

    kuyruk, dur = queue.Queue(maxsize=3), threading.Event()
    threading.Thread(target=_indirici, args=(t_ms, kuyruk, dur, kamera), daemon=True).start()
    fd, gecici_ad = tempfile.mkstemp(prefix="faceid_oynat_", suffix=".mp4")
    os.close(fd)
    gecici = Path(gecici_ad)
    saat0 = ms0 = None
    son_gonderim = 0.0
    try:
        while gecerli():
            try:
                tur, veri = kuyruk.get(timeout=30)
            except queue.Empty:
                isaretle(durum="hata: arşiv yanıt vermiyor")
                return
            if tur == "son":
                isaretle(durum="kayıt sonu")
                return
            if tur == "hata":
                isaretle(durum="hata: " + veri)
                return
            if tur == "atla":                   # kayıtta boşluk: oynatma saatini yeni ana taşı
                saat0 = ms0 = None
                continue
            govde, p_bas, _ = veri
            gecici.write_bytes(govde)
            cap = cv2.VideoCapture(str(gecici))
            try:
                while gecerli():
                    if not cap.grab():          # sadece çöz; renk dönüşümü gösterilecek karede (hızlı sarma)
                        break
                    ms = p_bas + int(cap.get(cv2.CAP_PROP_POS_MSEC))
                    if ms < t_ms:
                        continue
                    if tek:
                        ok, kare = cap.retrieve()
                        isaretle(ms=ms, durum="duraklatıldı")
                        _yaz(wfile, kare, ms, 1, "|| duraklatildi")
                        return
                    if saat0 is None:
                        saat0, ms0 = time.monotonic(), ms
                    hedef = saat0 + (ms - ms0) / 1000 / hiz
                    bekle = hedef - time.monotonic()
                    if bekle < -1.0:            # çok geride kaldıysak saati kaydır (indirme yavaşladı)
                        saat0 += -bekle
                        bekle = 0
                    if bekle > 0:
                        time.sleep(bekle)
                    if time.monotonic() - son_gonderim < 0.9 / MAX_FPS:
                        continue                # hızlı oynatmada kare atla
                    ok, kare = cap.retrieve()
                    if not ok:
                        continue
                    son_gonderim = time.monotonic()
                    isaretle(ms=ms, durum="oynatılıyor")
                    _yaz(wfile, kare, ms, hiz)
            finally:
                cap.release()
    finally:
        dur.set()
        try:                                     # indiriciyi kuyruktan kurtar
            while True:
                kuyruk.get_nowait()
        except queue.Empty:
            pass
        gecici.unlink(missing_ok=True)
