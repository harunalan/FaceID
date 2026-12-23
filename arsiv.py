"""Luxriot EVO bağlantısı: digest kimlik doğrulamalı istek açıcı ve arşiv parçaları.

Yalnız kamera kaynağı luxriot:<no> ise kullanılır: kamera.py (canlı yayın izni), okuyucu.py ve oynat.py (Kayıt izle:
/archive/<kamera>/stream ve /nextFrameTime). Giriş bilgileri .env'den okunur (LUXRIOT_URL, LUXRIOT_USER, LUXRIOT_PASS).
"""
import time
import urllib.error
import urllib.request

import ayarlar
import kamera

KAMERA = kamera.luxriot_no(kamera.ana())   # ana kamera Luxriot değilse boş (Kayıt izle kapalıdır)


def env_oku():
    return ayarlar.env()


class Arsiv:
    def __init__(self):
        env = env_oku()
        self.url = env["LUXRIOT_URL"].rstrip("/")
        pm = urllib.request.HTTPPasswordMgrWithDefaultRealm()
        pm.add_password(None, self.url, env["LUXRIOT_USER"], env["LUXRIOT_PASS"])
        self._pm = pm

    def _acici(self):   # iş parçacığı başına ayrı (digest sayaçları karışmasın)
        return urllib.request.build_opener(urllib.request.HTTPDigestAuthHandler(self._pm))

    def parca(self, acici, utcms):
        """utcms anından başlayan bir video parçası. Döner: (bayt, başlangıç_ms, bitiş_ms) ya da None."""
        for deneme in range(4):
            try:
                r = acici.open(f"{self.url}/archive/{KAMERA}/stream?time={utcms}&streamType=mainStream", timeout=120)
                govde = r.read()
                return govde, int(r.headers["X-Stream-Start-Time"]), int(r.headers["X-Stream-End-Time"])
            except urllib.error.HTTPError as e:
                if e.code == 500:          # o anda kayıt yok
                    return None
                time.sleep(2 * (deneme + 1))
            except (urllib.error.URLError, TimeoutError, ConnectionError, KeyError):
                time.sleep(2 * (deneme + 1))
        raise RuntimeError(f"Parça alınamadı: {utcms}")

    def sonraki_kare(self, acici, utcms):
        try:
            r = acici.open(f"{self.url}/archive/{KAMERA}/nextFrameTime?time={utcms}", timeout=30)
            return int(r.read().decode().strip().strip('"'))
        except (urllib.error.HTTPError, ValueError):
            return None
