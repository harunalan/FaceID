"""Kamera ve kapı kaydı (arayüzdeki "Cihazlar" sayfası). data/cihazlar.json:

  {"ana_ad": "Ana kamera",
   "kameralar": [{"id": "k3f2a9c01", "ad": "...", "kaynak": "rtsp://...", "taraf": "alt", "cizgi": [[x,y],[x,y]],
                  "kapi": "d81b2c4e0" | null, "etkin": true, "eklenme": "..."}],
   "kapilar":   [{"id": "d81b2c4e0", "ad": "...", "url": "http://...", "yontem": "GET", "etkin": true, "mod": "elle",
                  "eklenme": "..."}]}

KURALLAR:
  - Ana kamera (.env KAMERA_KAYNAK) ve ana kapı (.env KAPI_*) bu dosyada DEĞİLDİR; arayüzden silinemez,
    değiştirilemez. Ana kamera -> ana kapı otomatik yolu kapi.tetikle'dedir.
  - Ek kapının "mod" alanı: "elle" (varsayılan) = sadece arayüzdeki onaylı "Aç" düğmesi (kapi.elle_ac);
    "otomatik" = bu kapıya BAĞLI ek kameradan tanınan ve kapıya yetkisi olan (yetki.py) kişi için
    kapi.otomatik_ac ile açılır (güven eşiği, kişi takvimi, genel mod ve bekleme kilitleri aynen).
  - Bir kameraya en fazla bir kapı bağlanır; bir kapıya birden çok kamera bağlanabilir. Ek kameralar ana kapıya
    bağlanamaz.
  - Kamera ve kapı adresleri şifre içerebilir: ozet() arayüze yalnız şifresiz gösterimi verir.
"""
import json
import secrets
import threading
from datetime import datetime
from pathlib import Path

import ayarlar
import kamera
import kapi_http

DOSYA = Path("data/cihazlar.json")
ANA = "ana"                        # ana kameranın kimliği (canlı olaylarda "kamera" alanı yoksa da ana kameradır)
ANA_KAPI = "ana_kapi"              # sabit kapının kimliği
TARAFLAR = ("alt", "ust", "sol", "sag")   # görüntüde kameranın (kişinin geldiği yönün) bulunduğu kenar
KAPI_MODLARI = ("elle", "otomatik")
EN_COK_KAMERA, EN_COK_KAPI = 8, 30
_kilit = threading.Lock()


def _bos():
    return {"ana_ad": "Ana kamera", "kameralar": [], "kapilar": []}


def oku():
    with _kilit:
        try:
            d = json.loads(DOSYA.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            d = {}
    b = _bos()
    b.update({k: d[k] for k in b if isinstance(d.get(k), type(b[k]))})
    return b


def _yaz(d):
    with _kilit:
        DOSYA.parent.mkdir(parents=True, exist_ok=True)
        gecici = DOSYA.with_suffix(".tmp")
        gecici.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
        gecici.replace(DOSYA)


def _ad(v):
    ad = " ".join(str(v or "").split())
    if not 1 <= len(ad) <= 40:
        raise ValueError("Ad 1–40 karakter olmalı.")
    return ad


def _simdi():
    return datetime.now().isoformat(timespec="seconds")


def ana_kamera():
    return {"id": ANA, "ad": oku()["ana_ad"], "kaynak": kamera.ana(), "taraf": "alt",
            "kapi": ANA_KAPI, "etkin": True, "ana": True}


def ana_kapi():
    return {"id": ANA_KAPI, "ad": ayarlar.al("KAPI_ADI"), "etkin": True, "sabit": True, "mod": "otomatik"}


def kamera_bul(kid):
    if kid in (None, "", ANA):
        return ana_kamera()
    return next((k for k in oku()["kameralar"] if k["id"] == kid), None)


def kapi_bul(kid):
    """Ek kapı. Ana kapı için None döner: o kapı sadece kapi.py'deki sabit yoldan açılır."""
    k = next((k for k in oku()["kapilar"] if k["id"] == kid), None)
    if k is not None and k.get("mod") not in KAPI_MODLARI:
        k["mod"] = "elle"                  # eski kayıtlar (mod alanı yok) sadece elle
    return k


def cizgi_dogrula(c):
    try:
        c = [[int(v) for v in p] for p in c]
    except (TypeError, ValueError):
        raise ValueError("Geçersiz çizgi.") from None
    if len(c) != 2 or any(len(p) != 2 for p in c) or not all(0 <= p[0] <= 1920 and 0 <= p[1] <= 1920 for p in c):
        raise ValueError("Geçersiz çizgi.")
    return c


# ------------------------------------------------------------------ kameralar
def kamera_ekle(v):
    d = oku()
    if len(d["kameralar"]) >= EN_COK_KAMERA:
        raise ValueError(f"En fazla {EN_COK_KAMERA} ek kamera eklenebilir.")
    kaynak = kamera.dogrula(v.get("kaynak"))
    if kaynak == kamera.ana() or any(k["kaynak"] == kaynak for k in d["kameralar"]):
        raise ValueError("Bu kamera zaten ekli.")
    k = {"id": "k" + secrets.token_hex(4), "ad": _ad(v.get("ad")), "kaynak": kaynak, "taraf": "alt",
         "cizgi": [[560, 760], [1360, 760]], "kapi": None, "etkin": True, "eklenme": _simdi()}
    _kamera_alanlari(k, v, d)
    d["kameralar"].append(k)
    _yaz(d)
    return k


def _kamera_alanlari(k, v, d):
    if "ad" in v:
        k["ad"] = _ad(v["ad"])
    if "taraf" in v:
        if v["taraf"] not in TARAFLAR:
            raise ValueError("Geçersiz yön.")
        k["taraf"] = v["taraf"]
    if "kapi" in v:
        if v["kapi"] not in (None, "") and not any(x["id"] == v["kapi"] for x in d["kapilar"]):
            raise ValueError("Kapı bulunamadı. Ek kameralar sadece Cihazlar'dan eklenen kapılara bağlanabilir "
                             "(ana kapı ana kameraya bağlıdır).")
        k["kapi"] = v["kapi"] or None
    if "etkin" in v:
        if not isinstance(v["etkin"], bool):
            raise ValueError("Geçersiz değer.")
        k["etkin"] = v["etkin"]
    if "cizgi" in v:
        k["cizgi"] = cizgi_dogrula(v["cizgi"])


def kamera_guncelle(v):
    d = oku()
    if v.get("id") == ANA:                 # ana kamerada sadece görünen ad değişir; çizgisi canli.py'de (data/canli/ayar.json)
        if set(v) - {"id", "ad"}:
            raise ValueError("Ana kameranın sadece adı değiştirilebilir.")
        d["ana_ad"] = _ad(v.get("ad"))
        _yaz(d)
        return ana_kamera()
    k = next((k for k in d["kameralar"] if k["id"] == v.get("id")), None)
    if k is None:
        raise ValueError("Kamera bulunamadı.")
    _kamera_alanlari(k, v, d)
    _yaz(d)
    return k


def kamera_sil(kid):
    if kid == ANA:
        raise ValueError("Ana kamera silinemez.")
    d = oku()
    n = len(d["kameralar"])
    d["kameralar"] = [k for k in d["kameralar"] if k["id"] != kid]
    if len(d["kameralar"]) == n:
        raise ValueError("Kamera bulunamadı.")
    _yaz(d)


# ------------------------------------------------------------------ kapılar
def kapi_ekle(v):
    """Kapı = HTTP isteğiyle açılan röle (kapi_http.py)."""
    d = oku()
    if len(d["kapilar"]) >= EN_COK_KAPI:
        raise ValueError(f"En fazla {EN_COK_KAPI} kapı eklenebilir.")
    url, yontem = kapi_http.dogrula(v.get("url"), v.get("yontem"))
    if url == ayarlar.al("KAPI_HTTP_URL") or any(k["url"] == url for k in d["kapilar"]):
        raise ValueError("Bu kapı adresi zaten ekli.")
    mod = v.get("mod") or "elle"
    if mod not in KAPI_MODLARI:
        raise ValueError("Geçersiz açma şekli.")
    k = {"id": "d" + secrets.token_hex(4), "ad": _ad(v.get("ad")), "url": url, "yontem": yontem, "etkin": True, "mod": mod,
         "eklenme": _simdi()}
    d["kapilar"].append(k)
    _yaz(d)
    return k


def kapi_guncelle(v):
    d = oku()
    k = next((k for k in d["kapilar"] if k["id"] == v.get("id")), None)
    if k is None:
        raise ValueError("Kapı bulunamadı.")
    if set(v) - {"id", "ad", "etkin", "mod"}:
        raise ValueError("Kapının sadece adı, açma şekli ve açık/kapalı durumu değiştirilebilir (adres için silip yeniden ekleyin).")
    if "mod" in v:
        if v["mod"] not in KAPI_MODLARI:
            raise ValueError("Geçersiz açma şekli.")
        k["mod"] = v["mod"]
    if "ad" in v:
        k["ad"] = _ad(v["ad"])
    if "etkin" in v:
        if not isinstance(v["etkin"], bool):
            raise ValueError("Geçersiz değer.")
        k["etkin"] = v["etkin"]
    _yaz(d)
    return k


def kapi_sil(kid):
    d = oku()
    n = len(d["kapilar"])
    d["kapilar"] = [k for k in d["kapilar"] if k["id"] != kid]
    if len(d["kapilar"]) == n:
        raise ValueError("Kapı bulunamadı.")
    for kam in d["kameralar"]:             # bu kapıya bağlı kameraların bağı kalkar
        if kam.get("kapi") == kid:
            kam["kapi"] = None
    _yaz(d)


def ozet():
    """Arayüze giden liste: adreslerin yerine şifresiz gösterimleri ("adres")."""
    d = oku()
    http = ayarlar.al("KAPI_SISTEMI").strip().lower() == "http"
    kameralar = [dict(k, adres=kamera.goster(k["kaynak"])) for k in [ana_kamera()] + d["kameralar"]]
    kapilar = [dict(ana_kapi(), adres=kapi_http.goster(ayarlar.al("KAPI_HTTP_URL")) if http else "kapı bağlı değil, yalnız kayıt")]
    kapilar += [dict(k, adres=kapi_http.goster(k["url"]), mod=k["mod"] if k.get("mod") in KAPI_MODLARI else "elle") for k in d["kapilar"]]
    for x in kameralar + kapilar:
        x.pop("kaynak", None)
        x.pop("url", None)
    return {"kameralar": kameralar, "kapilar": kapilar,
            "taraflar": list(TARAFLAR), "en_cok_kamera": EN_COK_KAMERA, "en_cok_kapi": EN_COK_KAPI}
