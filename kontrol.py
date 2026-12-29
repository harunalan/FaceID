"""Kurulum kontrolü: .env ayarlarını, modelleri ve (istenirse) kamerayı doğrular. Hiçbir şeyi değiştirmez, kapı açmaz.
    python kontrol.py          -> ayarlar + dosyalar
    python kontrol.py --ag     -> + kameradan bir kare alır, kapı cihazına ulaşılabildiğine bakar (istek göndermez)
"""
import socket
import sys
from pathlib import Path
from urllib.parse import urlsplit

import ayarlar
import kamera
from modelleri_indir import MODELLER


def _saklama_kontrol():
    """Kayıt saklama süresi 1-30 gün; video/fotoğraf süresi bunu aşamaz."""
    gun = ayarlar.tamsayi("FACEID_KAYIT_GUN")
    if not 1 <= gun <= 30:
        raise ValueError(f".env: FACEID_KAYIT_GUN 1-30 olmalı (şu an {gun})")
    for ad in ("FACEID_VIDEO_GUN", "FACEID_FOTO_GUN"):
        if ayarlar.tamsayi(ad) > gun:
            raise ValueError(f".env: {ad} ({ayarlar.tamsayi(ad)}) FACEID_KAYIT_GUN'dan ({gun}) büyük olamaz")


def _ag_kontrol():
    """Arayüz ağa açılacaksa HTTPS zorunlu (galeri.py da aynı kuralla başlamayı reddeder)."""
    dinle = ayarlar.al("FACEID_DINLE") or "127.0.0.1"
    sert, anah = ayarlar.al("FACEID_TLS_SERTIFIKA"), ayarlar.al("FACEID_TLS_ANAHTAR")
    if dinle not in ("127.0.0.1", "0.0.0.0"):
        raise ValueError(".env: FACEID_DINLE 127.0.0.1 ya da 0.0.0.0 olmalı")
    if (sert or anah) and not (Path(sert).is_file() and Path(anah).is_file()):
        raise ValueError(".env: FACEID_TLS_SERTIFIKA / FACEID_TLS_ANAHTAR dosyası bulunamadı")
    if dinle == "0.0.0.0" and not (sert and anah):
        raise ValueError(".env: arayüz ağa açılacaksa (FACEID_DINLE=0.0.0.0) HTTPS sertifikası zorunlu")
    if dinle == "0.0.0.0" and not ayarlar.al("FACEID_ADRES"):
        raise ValueError(".env: arayüz ağa açılacaksa FACEID_ADRES gerekli")


def _luxriot_kontrol():
    if ayarlar.al("LUXRIOT_KAMERA") or kamera.ana().startswith("luxriot:"):
        for ad in ("LUXRIOT_URL", "LUXRIOT_USER", "LUXRIOT_PASS"):
            ayarlar.al(ad, zorunlu=True)


def main():
    hata = []
    for f in (kamera.ana, _luxriot_kontrol, ayarlar.cizgi, lambda: ayarlar.saat("FACEID_CALISMA_BASLA"), lambda: ayarlar.saat("FACEID_CALISMA_BITIS"),
              lambda: ayarlar.tamsayi("FACEID_PORT"),
              lambda: ayarlar.tamsayi("FACEID_OTURUM_SAAT"), lambda: ayarlar.tamsayi("FACEID_BOSTA_DAKIKA"), _ag_kontrol,
              _saklama_kontrol):
        try:
            f()
        except ValueError as x:
            if str(x) not in hata:
                hata.append(str(x))
    hata += [f"model eksik: models/{m} (python modelleri_indir.py)" for m, (_, boyut, _) in MODELLER.items()
             if not (p := ayarlar.KOK / "models" / m).exists() or p.stat().st_size != boyut]
    if not hata:
        try:
            import kapi
            print(f"Kapı: {kapi.KAPI} ({kapi.aciklama()}), en az %{kapi.MIN_GUVEN} güven, {kapi.BEKLEME_SN:g} sn bekleme")
            import cihazlar
            ana = cihazlar.ana_kamera()
            print("Kamera: " + {"adres": lambda: kamera.goster(kamera.ana()), "yok": lambda: "henüz bağlanmadı (arayüz > Cihazlar)",
                                "luxriot": lambda: "Luxriot " + ana["luxriot"]}.get(ana["kaynak"], lambda: "IP kamera (arayüzden bağlandı)")())
        except Exception as x:          # noqa: BLE001
            hata.append(f"kapı ayarı: {x}")
    print(f"Arayüz: http://127.0.0.1:{ayarlar.al('FACEID_PORT')}/  | çalışma saatleri "
          f"{ayarlar.al('FACEID_CALISMA_BASLA')}-{ayarlar.al('FACEID_CALISMA_BITIS')}")

    if "--ag" in sys.argv and not hata:
        try:
            if ana["kaynak"] == "adres":
                cap = kamera.ac(kamera.ana())
                try:
                    ok, kare = cap.read()
                finally:
                    cap.release()
                if not ok:
                    raise ConnectionError("bağlanıldı ama görüntü gelmedi")
                print(f"Kameradan görüntü alındı ({kare.shape[1]}x{kare.shape[0]})")
            elif ana["kaynak"] in ("rtsp", "hibrit"):
                import cv2
                import rtsp
                rtsp.tek_kare(cv2, cihazlar.rtsp_ayari(cihazlar.ANA))
                print("Kameradan görüntü alındı")
            elif ana["kaynak"] == "luxriot":
                import canli
                canli.tek_kare(ana["luxriot"])
                print("Luxriot'tan görüntü alındı")
        except Exception as x:          # noqa: BLE001
            hata.append(f"kamera: {x}")
        if kapi.SISTEM == "http":
            p = urlsplit(ayarlar.al("KAPI_HTTP_URL"))
            try:
                socket.create_connection((p.hostname, p.port or (443 if p.scheme == "https" else 80)), timeout=5).close()
                print("Kapı cihazına ulaşılabiliyor (istek gönderilmedi)")
            except OSError as x:
                hata.append(f"kapı cihazına ulaşılamıyor ({x})")

    if hata:
        print("\nSORUNLAR:\n  - " + "\n  - ".join(hata))
        sys.exit(1)
    print("\nKontrol tamam.")


if __name__ == "__main__":
    main()
