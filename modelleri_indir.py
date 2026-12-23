"""Yüz ve kişi modellerini resmî kaynaklarından models/ klasörüne indirir (toplam ~297 MB) ve SHA-256 ile doğrular.
Var olan ve doğru olan dosya yeniden indirilmez.      python modelleri_indir.py
"""
import hashlib
import os
import sys
import urllib.request
from pathlib import Path

ZOO = "https://media.githubusercontent.com/media/opencv/opencv_zoo/main/models"
MODELLER = {                                       # ad: (adres, boyut, sha256)
    "auraface_glintr100.onnx": (
        "https://huggingface.co/fal/AuraFace-v1/resolve/main/glintr100.onnx", 260694151,
        "a7933ea5330113b01c9b60351d8f4c33003f145d8470ac5f0e52ee2effe25c60"),
    "face_detection_yunet_2023mar.onnx": (
        f"{ZOO}/face_detection_yunet/face_detection_yunet_2023mar.onnx", 232589,
        "8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4"),
    "object_detection_yolox_2022nov.onnx": (
        f"{ZOO}/object_detection_yolox/object_detection_yolox_2022nov.onnx", 35858002,
        "c5c2d13e59ae883e6af3b45daea64af4833a4951c92d116ec270d9ddbe998063"),
}
KLASOR = Path(__file__).resolve().parent / "models"


def dogru(yol, boyut, ozet):
    if not yol.is_file() or yol.stat().st_size != boyut:
        return False
    h = hashlib.sha256()
    with open(yol, "rb") as f:
        while b := f.read(1 << 20):
            h.update(b)
    return h.hexdigest() == ozet


def indir(ad, adres, boyut, ozet):
    hedef, gecici = KLASOR / ad, KLASOR / (ad + ".iniyor")
    if dogru(hedef, boyut, ozet):
        print(f"{ad}: hazır", flush=True)
        return
    print(f"{ad}: indiriliyor ({boyut / 1e6:.0f} MB)", flush=True)
    try:
        n, son = 0, -1
        with urllib.request.urlopen(adres, timeout=60) as r, open(gecici, "wb") as f:
            while b := r.read(1 << 20):
                f.write(b)
                n += len(b)
                if n * 10 // boyut > son:
                    son = n * 10 // boyut
                    print(f"  %{min(100, son * 10)}", flush=True)
        if not dogru(gecici, boyut, ozet):
            raise ValueError("inen dosya beklenen dosya değil (SHA-256 uyuşmuyor), silindi")
        os.replace(gecici, hedef)
    finally:
        gecici.unlink(missing_ok=True)


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except (AttributeError, ValueError):
        pass
    try:
        import truststore                          # kurumsal ağlarda Windows sertifika deposu
        truststore.inject_into_ssl()
    except ImportError:
        pass
    KLASOR.mkdir(exist_ok=True)
    try:
        for ad, bilgi in MODELLER.items():
            indir(ad, *bilgi)
    except (OSError, ValueError) as e:
        sys.exit(f"HATA: {e}")
    print("Modeller hazır.")
