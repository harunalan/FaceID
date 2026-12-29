"""Model çalıştırma motoru: onnxruntime varsa onu, yoksa OpenCV dnn'i kullanır.

onnxruntime hem daha hızlıdır hem de çalışırken Python kilidini (GIL) bırakır: imzalar gerçekten paralel çıkarılır.

Her çalıştırma en çok FACEID_IS_PARCACIGI çekirdek kullanır (.env).
"""
import os

import cv2
import numpy as np

import ayarlar

_n = ayarlar.al("FACEID_IS_PARCACIGI").strip().lower()
IS_PARCACIGI = (max(1, min(4, (os.cpu_count() or 2) // 2)) if _n == "otomatik"
                else max(1, min(16, ayarlar.tamsayi("FACEID_IS_PARCACIGI"))))
_ISTENEN = ayarlar.al("FACEID_MOTOR").strip().lower() or "onnxruntime"
if _ISTENEN not in ("onnxruntime", "opencv"):
    raise ValueError(f".env: FACEID_MOTOR onnxruntime ya da opencv olmalı (şu an: {_ISTENEN!r})")
try:
    if _ISTENEN != "onnxruntime":
        raise ImportError
    import onnxruntime as ort
    MOTOR = "onnxruntime"
except ImportError:
    ort = None
    MOTOR = "opencv"


class Model:
    """ONNX modeli. calistir(blob) -> ilk çıktı (numpy). Bir örnek birden çok iş parçacığından çağrılabilir
    (onnxruntime oturumu iş parçacığı güvenli; OpenCV dnn değil -> kilitle korunur)."""

    def __init__(self, yol):
        self.yol = str(yol)
        if MOTOR == "onnxruntime":
            so = ort.SessionOptions()
            so.intra_op_num_threads = IS_PARCACIGI
            so.inter_op_num_threads = 1
            so.add_session_config_entry("session.force_spinning_stop", "1")   # iş bitince çekirdekler boşa dönmesin: aynı hız, ~%25 az işlemci
            so.log_severity_level = 3            # AuraFace toplu çıktı boyu uyarısı (1x512 bildirilmiş, 2x512 dönüyor) zararsız
            self._s = ort.InferenceSession(self.yol, so, providers=["CPUExecutionProvider"])
            self._ad = self._s.get_inputs()[0].name
        else:
            import threading
            self._net = cv2.dnn.readNetFromONNX(self.yol) if self.yol.endswith(".onnx") else cv2.dnn.readNet(self.yol)
            self._kilit = threading.Lock()

    def calistir(self, blob):
        if MOTOR == "onnxruntime":
            return self._s.run(None, {self._ad: np.ascontiguousarray(blob, dtype=np.float32)})[0]
        with self._kilit:
            self._net.setInput(blob)
            return self._net.forward()


class Imza:
    """AuraFace imzası: yüz + aynası, ikisinin normalize ortalaması (eski canli._imza ile aynı sonuç)."""

    def __init__(self, yol):
        self.m = Model(yol)
        self.toplu = MOTOR == "onnxruntime"       # OpenCV dnn bu modelde toplu çalışmayı güvenilir yapmıyor

    def cikar(self, img224):
        x = cv2.resize(img224, (112, 112), interpolation=cv2.INTER_AREA)
        blob = cv2.dnn.blobFromImages([x, cv2.flip(x, 1)], 1 / 127.5, (112, 112), (127.5,) * 3, swapRB=True)
        if self.toplu:
            f = self.m.calistir(blob).reshape(2, -1)
        else:
            f = np.stack([self.m.calistir(blob[i:i + 1]).flatten() for i in range(2)])
        f = f / (np.linalg.norm(f, axis=1, keepdims=True) + 1e-9)
        t = f.sum(0)
        return t / (np.linalg.norm(t) + 1e-9)
