"""Gösterim için yüz görüntüsünü hafifçe aydınlatır.

Yapay zekâ ile netleştirme bilerek yapılmaz: küçük ve sıkıştırılmış yüzlerde gerçek ayrıntı ekleyemez, uydurur.
Tanıma bu görüntüyü değil, ham kareleri kullanır.
"""
import cv2
import numpy as np


def isik_duzelt(img):
    """Yumuşak ışık: sadece karanlık yüzü hafifçe aydınlatır. Kontrast germe yok, renkler korunur
    (sadece parlaklık kanalı değişir), sonuç %70 düzeltilmiş + %30 orijinal karışımıdır."""
    lab = cv2.cvtColor(img, cv2.COLOR_BGR2LAB)
    h, w = img.shape[:2]
    m = float(np.median(lab[int(h * .3):int(h * .8), int(w * .25):int(w * .75), 0])) / 255
    if m >= 0.40:
        return img
    gama = float(np.clip(np.log(0.45) / np.log(max(m, 0.05)), 0.6, 1.0))
    tablo = (255 * (np.arange(256) / 255) ** gama).astype(np.uint8)
    lab[..., 0] = cv2.addWeighted(cv2.LUT(lab[..., 0], tablo), 0.7, lab[..., 0], 0.3, 0)
    return cv2.cvtColor(lab, cv2.COLOR_LAB2BGR)
