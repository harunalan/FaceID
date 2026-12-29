"""Kamera ve kapı kaydı (arayüzdeki "Cihazlar" sayfası). data/cihazlar.json:

  {"ana_ad": "Ana kamera", "ana_calisma": "kapi",
   "kameralar": [{"id": "k12", "ad": "...", "luxriot": "12", "taraf": "alt", "cizgi": [[x,y],[x,y]],
                  "kapi": "d81b2c4e0" | null, "etkin": true, "eklenme": "..."},
                 {"id": "r3fa9c1", "ad": "...", "kaynak": "rtsp" | "luxriot" | "hibrit", "luxriot": "" | "13",
                  "rtsp": {"surum": "..."}, ...}],      <- IP, kullanıcı, şifre burada DEĞİL (kamera_sifre.py)
   "kapilar":   [{"id": "d81b2c4e0", "ad": "...", "yontem": "GET", "etkin": true, "mod": "elle", "eklenme": "..."},
                                                        <- HTTP rölesi; açma adresi burada DEĞİL (kamera_sifre.py)
                 {"id": "z3fa9c1d2", "ad": "...", "tur": "zkteco", "model": "...", "seri": "...", "denendi": false, ...}]}
                                                        <- ZKTeco kapısı; IP ve şifresi burada DEĞİL (kamera_sifre.py)

KURALLAR:
  - Ana kamera ve ana kapı (.env KAPI_*) bu dosyada DEĞİLDİR; arayüzden silinemez. Ana kamera -> ana kapı otomatik
    yolu kapi.tetikle'dedir.
  - Ek kapının "mod" alanı: "elle" (varsayılan) = sadece arayüzdeki onaylı "Aç" düğmesi (kapi.elle_ac); "otomatik" = bu
    kapıya BAĞLI ek kameradan tanınan ve kapıya yetkisi olan (yetki.py) kişi için kapi.otomatik_ac ile açılır (güven
    eşiği, kişi takvimi, genel mod ve bekleme kilitleri aynen).
  - Bir kameraya en fazla bir kapı, bir kapıya da en fazla bir kamera bağlanır; yeni bağ eskisinin yerine geçer. Ek
    kameralar ana kapıya bağlanamaz.
"""
import ipaddress
import json
import re
import secrets
import threading
from datetime import datetime
from pathlib import Path

import ayarlar
import kamera
import kamera_sifre
import kapi_http

DOSYA = Path("data/cihazlar.json")
ANA = "ana"                        # ana kameranın kimliği (canlı olaylarda "kamera" alanı yoksa da ana kameradır)
ANA_KAPI = "ana_kapi"              # sabit kapının kimliği
KAYNAKLAR = ("rtsp", "luxriot", "hibrit")
TARAFLAR = ("alt", "ust", "sol", "sag")   # görüntüde kameranın (kişinin geldiği yönün) bulunduğu kenar
KAPI_MODLARI = ("elle", "otomatik")
CALISMALAR = ("izle", "tani", "kapi")     # kameranın görevi: yalnız görüntü | tanıma, kapı açmaz | tanıma + otomatik kapı (varsayılan)
EN_COK_KAMERA, EN_COK_KAPI = 8, 30
_kilit = threading.Lock()


def _bos():
    return {"ana_ad": "Ana kamera", "ana_calisma": "kapi", "kameralar": [], "kapilar": []}


def oku():
    with _kilit:
        try:
            d = json.loads(DOSYA.read_text(encoding="utf-8"))
        except FileNotFoundError:
            d = {}
        except (OSError, ValueError):
            d = {"ana_calisma": "tani"}         # ayar okunamıyor: kapıyı açma tarafında kalma
    b = _bos()
    b.update({k: d[k] for k in b if isinstance(d.get(k), type(b[k]))})
    b["kameralar"] = [k for k in b["kameralar"] if "luxriot" in k]      # eski sürümün adresli kamera kaydı: yeniden eklenmeli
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


def calisma(k):
    """Kaydın çalışma şekli. Alan yoksa eski kayıt: tanıma + kapı. Tanınmayan değer kapı açmaz."""
    c = k.get("calisma", "kapi")
    return c if c in CALISMALAR else "tani"


def _calisma_dogrula(c):
    if c not in CALISMALAR:
        raise ValueError("Geçersiz çalışma şekli.")
    return c


def _simdi():
    return datetime.now().isoformat(timespec="seconds")


def _ana_kaynak():
    """Ana kameranın bağlantısı: "adres" = .env KAMERA_KAYNAK, "yok" = henüz bağlanmadı, diğerleri KAYNAKLAR."""
    if ayarlar.al("KAMERA_KAYNAK").strip():
        return "adres"
    s = {"rtsp": "hibrit", "yalniz_rtsp": "rtsp"}.get(ayarlar.al("FACEID_KAYNAK").strip().lower(), "luxriot")
    if s == "luxriot" and not ayarlar.al("LUXRIOT_KAMERA"):
        return "rtsp" if ayarlar.al("RTSP_IP") else "yok"
    return s


def ana_kamera():
    d = oku()
    return {"id": ANA, "ad": d["ana_ad"], "calisma": calisma({"calisma": d["ana_calisma"]}), "luxriot": ayarlar.al("LUXRIOT_KAMERA"), "taraf": "alt",
            "kapi": ANA_KAPI, "etkin": True, "ana": True, "kaynak": _ana_kaynak()}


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


def yon_dogrula(yon, cizgi):
    """Giriş yönü: çizginin girenlerin geçtiği tarafında bir nokta [x, y]. Çizginin üstündeyse yön belli olmaz."""
    try:
        x, y = (int(v) for v in yon)
    except (TypeError, ValueError):
        raise ValueError("Giriş yönünü de gösterin. Sayfa eskiyse yenileyin.") from None
    (ax, ay), (bx, by) = cizgi
    boy = ((bx - ax) ** 2 + (by - ay) ** 2) ** 0.5
    if boy < 40:
        raise ValueError("Çizgi çok kısa.")
    if not (0 <= x <= 1920 and 0 <= y <= 1920) or abs((bx - ax) * (y - ay) - (by - ay) * (x - ax)) / boy < 8:
        raise ValueError("Yön belli değil: çizgiden biraz uzağa tıklayın.")
    return [x, y]


# ------------------------------------------------------------------ kameralar
def kamera_ekle(v):
    d = oku()
    if len(d["kameralar"]) >= EN_COK_KAMERA:
        raise ValueError(f"En fazla {EN_COK_KAMERA} ek kamera eklenebilir.")
    kaynak, no, ayar = baglanti_formdan(v)
    kid = "k" + no
    if kaynak != "luxriot" or any(k["id"] == kid for k in d["kameralar"]):
        kid = "r" + secrets.token_hex(4)
    k = {"id": kid, "ad": _ad(v.get("ad")), "luxriot": no, "taraf": "alt",
         "cizgi": [[560, 760], [1360, 760]], "kapi": None, "etkin": True, "eklenme": _simdi()}
    _kamera_alanlari(k, v, d)
    _baglanti_yaz(k, kaynak, no, ayar)
    d["kameralar"].append(k)
    _yaz(d)
    return k


def _luxriot_no(v, d, haric=None):
    no = str(v or "").strip()
    if not re.fullmatch(r"[0-9]{1,9}", no):
        raise ValueError("Luxriot kamera numarası bir sayı olmalı.")
    if (haric != ANA and no == ayarlar.al("LUXRIOT_KAMERA")) or any(k["luxriot"] == no and k["id"] != haric and k.get("kaynak") != "rtsp" for k in d["kameralar"]):
        raise ValueError(f"{no} numaralı kamera zaten ekli.")
    return no


# ---- Bağlantı: "rtsp" yalnız kameradan, "luxriot" yalnız sunucudan, "hibrit" RTSP + kesilince Luxriot kaydı.
# RTSP bilgilerinin tamamı şifreli dosyada (kamera_sifre.py); burada yalnız "surum" durur (değişince kamera yeniden bağlanır).
# RTSP ayar demeti rtsp.py ile aynı: (ip, port, kullanıcı, şifre, yol)
def _rtsp_bilgi(kid):
    """Kayıtlı RTSP bilgisi (şifre dahil) ya da None. Ana kameranınki ayarlar.py'den (şifreli kayıt ya da .env)."""
    if kid == ANA:
        if not ayarlar.al("RTSP_IP"):
            return None
        return {"ip": ayarlar.al("RTSP_IP"), "port": int(ayarlar.al("RTSP_PORT") or 554), "kullanici": ayarlar.al("RTSP_KULLANICI"),
                "sifre": ayarlar.al("RTSP_SIFRE"), "yol": ayarlar.al("RTSP_YOL").strip()}
    return kamera_sifre.al(kid)


def rtsp_gorunen(kid):
    """Arayüze giden kısım: şifre yok."""
    try:
        b = _rtsp_bilgi(kid)
    except (ValueError, OSError) as e:
        return {"sorun": str(e)}
    return {a: b[a] for a in ("ip", "port", "kullanici", "yol")} if b else None


def rtsp_formdan(r, eski_id=None):
    """Formdaki RTSP bilgilerini doğrular. eski_id: kayıtlı kamera; şifre boşsa kayıtlı şifre kullanılır, ama yalnız IP, port
    ve kullanıcı aynıysa (kayıtlı şifre başka bir adrese gönderilmesin)."""
    if not isinstance(r, dict):
        raise ValueError("RTSP bilgileri eksik.")
    # Tek kutu: "192.168.1.20", "192.168.1.20:8554", "rtsp://192.168.1.20/yayin1" ya da kameranın web adresi.
    # Port / yayın adresi yazılmadıysa port 0, yol "" döner: rtsp.port_bul ve rtsp.bul bulur.
    m = re.fullmatch(r"(?:(rtsp|https?)://)?(?:[^@/\s]*@)?([0-9.]{7,15})(?::([0-9]{1,5}))?(/\S*)?", str(r.get("ip") or "").strip())
    try:
        ip = str(ipaddress.IPv4Address(m[2] if m else ""))
    except ValueError:
        raise ValueError("Kamera IP adresi geçersiz (ör. 192.168.1.20).") from None
    web = (m[1] or "").startswith("http")
    port = str(r.get("port") or (not web and m[3]) or "0").strip()
    if not re.fullmatch(r"[0-9]{1,5}", port) or not 0 <= int(port) <= 65535:
        raise ValueError("Port 1–65535 arasında bir sayı olmalı.")
    port = int(port)
    kul, sifre, yol = str(r.get("kullanici") or "").strip(), str(r.get("sifre") or ""), str(r.get("yol") or (not web and m[4]) or "").strip()
    yol = "" if yol == "/" else yol
    if not re.fullmatch(r"[^\s\"\\:\x00-\x1f]{1,64}", kul):
        raise ValueError("Kamera kullanıcı adını yazın (boşluk, tırnak ve iki nokta içeremez).")
    if len(sifre) > 128 or re.search(r"[\x00-\x1f]", sifre):
        raise ValueError("Kamera şifresi geçersiz.")
    if yol and not yol.startswith("/"):
        yol = "/" + yol
    if "@" in yol or "://" in yol or not re.fullmatch(r"[!-~]{0,200}", yol):
        raise ValueError("Yayın adresine yalnız IP'den sonraki kısmı yazın (ör. /Streaming/Channels/101).")
    if not sifre:
        e = _rtsp_bilgi(eski_id) if eski_id else None
        if not e or not e["sifre"]:
            raise ValueError("Kamera şifresini yazın.")
        if (e["ip"], e["port"], e["kullanici"]) != (ip, port or e["port"], kul):
            raise ValueError("IP, port ya da kullanıcı değiştiği için şifreyi yeniden yazın.")
        port, yol = e["port"], yol or e["yol"]
        sifre = e["sifre"]
    return ip, port, kul, sifre, yol


def rtsp_ayari(kid):
    """Kayıtlı kameranın bağlantı bilgisi (okuyucu işlemi kullanır)."""
    b = _rtsp_bilgi(kid)
    if not b:
        raise ValueError("RTSP bilgisi kayıtlı değil.")
    return b["ip"], b["port"], b["kullanici"], b["sifre"], b["yol"]


def baglanti_formdan(v, kid=None):
    """Ekleme / bağlantı değiştirme isteğini doğrular. kid: var olan kamera. Döner: (kaynak, luxriot no, rtsp ayarı | None)."""
    kaynak = v.get("kaynak") or "luxriot"
    if kaynak not in KAYNAKLAR:
        raise ValueError("Geçersiz bağlantı türü.")
    if kid == ANA:
        no = ayarlar.al("LUXRIOT_KAMERA") if kaynak == "rtsp" else _luxriot_no(v.get("luxriot"), oku(), haric=ANA)
    elif kaynak == "rtsp":
        no = (kamera_bul(kid) or {}).get("luxriot", "") if kid else ""     # kullanılmaz; türe geri dönülürse hatırlansın
    else:
        no = _luxriot_no(v.get("luxriot"), oku(), haric=kid)
    ayar = None
    if kaynak != "luxriot":
        ayar = rtsp_formdan(v.get("rtsp"), kid)
        _rtsp_tekrar(ayar, kid)
    return kaynak, no, ayar


def _baglanti_yaz(k, kaynak, no, ayar):
    k["kaynak"], k["luxriot"] = kaynak, no
    if ayar:
        if not ayar[1]:
            raise ValueError("Kameranın portu bulunamadı.")
        kamera_sifre.kaydet(k["id"], dict(zip(("ip", "port", "kullanici", "sifre", "yol"), ayar)))
        k["rtsp"] = {"surum": secrets.token_hex(4)}


def _rtsp_tekrar(ayar, haric):
    for k in [ana_kamera()] + oku()["kameralar"]:
        if k["id"] == haric or k.get("kaynak", "luxriot") not in ("rtsp", "hibrit"):
            continue
        r = rtsp_gorunen(k["id"])
        if r and "ip" in r and r["ip"] == ayar[0] and ayar[1] in (0, r["port"]) and (not r["yol"] or not ayar[4] or "/" + r["yol"].lstrip("/") == ayar[4]):
            raise ValueError(f"Bu kamera zaten ekli ({k['ad']}).")


def ana_baglanti(kaynak, no, ayar):
    """Ana kameranın bağlantısı: şifreli kayda yazılır, .env'deki karşılıkları boşaltılır."""
    yeni = {"FACEID_KAYNAK": {"rtsp": "yalniz_rtsp", "hibrit": "rtsp", "luxriot": "otomatik"}[kaynak], "LUXRIOT_KAMERA": no, "KAMERA_KAYNAK": ""}
    if ayar:
        yeni.update(zip(("RTSP_IP", "RTSP_PORT", "RTSP_KULLANICI", "RTSP_SIFRE", "RTSP_YOL"), ayar))
    ayarlar.guvenli_kaydet(yeni)


# ---- Luxriot sunucusu (tüm kameralar ve Kayıt izle için ortak)
def luxriot_ozet():
    var = bool(ayarlar.al("LUXRIOT_USER") and ayarlar.al("LUXRIOT_PASS"))
    return {"kayitli": var, "url": ayarlar.al("LUXRIOT_URL") if var else "", "kullanici": ayarlar.al("LUXRIOT_USER"), "sifre_var": bool(ayarlar.al("LUXRIOT_PASS")),
            "duz_metin": ayarlar.duz_metin("LUXRIOT_PASS")}


def luxriot_silinebilir():
    """Yalnız Luxriot'tan izlenen kamera varken sunucu silinmez (kamera görüntüsüz kalırdı)."""
    l = [k["ad"] for k in [ana_kamera()] + oku()["kameralar"] if (k.get("kaynak") or "luxriot") == "luxriot"]
    if l:
        raise ValueError(f"Önce şu kameraları silin ya da IP'ye bağlayın; yalnız Luxriot'tan izleniyorlar: {', '.join(l)}.")


# ---- Saklama süreleri (gün; en çok 30, KVKK) ve ana kameranın kişi aranan bölgesi
def saklama_ozet():
    return {"video": ayarlar.tamsayi("FACEID_VIDEO_GUN"), "foto": ayarlar.tamsayi("FACEID_FOTO_GUN"),
            "kayitsiz": max(2, round(ayarlar.tamsayi("FACEID_KAYITSIZ_SAAT") / 24)), "en_cok": min(30, ayarlar.tamsayi("FACEID_KAYIT_GUN"))}


def saklama_formdan(v):
    en_cok = saklama_ozet()["en_cok"]
    for a, en_az, ad in (("video", 1, "Video"), ("foto", 1, "Fotoğraf"), ("kayitsiz", 2, "Tanınmayan kişi")):
        if type(v.get(a)) is not int or not en_az <= v[a] <= en_cok:
            raise ValueError(f"{ad} süresi {en_az}–{en_cok} gün arasında olmalı.")
    return {"FACEID_VIDEO_GUN": str(v["video"]), "FACEID_FOTO_GUN": str(v["foto"]), "FACEID_KAYITSIZ_SAAT": str(v["kayitsiz"] * 24)}


def bolge_formdan(b):
    """b: None = tüm görüntü ya da [x0, y0, x1, y1] (1920 genişlikte)."""
    if b is None:
        return ""
    if not isinstance(b, list) or len(b) != 4 or any(type(x) is not int for x in b) or not (0 <= b[0] < b[2] <= 1920 and 0 <= b[1] < b[3] <= 1920):
        raise ValueError("Bölge geçersiz.")
    if b[2] - b[0] < 200 or b[3] - b[1] < 200:
        raise ValueError("Bölge çok küçük; daha büyük çizin.")
    return ",".join(map(str, b))


def luxriot_formdan(v):
    url = str(v.get("url") or "").strip().rstrip("/")
    if "://" not in url:
        url = "http://" + url
    m = re.fullmatch(r"(https?)://([A-Za-z0-9.-]{1,200})(?::([0-9]{1,5}))?", url)
    if not m or (m[3] and not 1 <= int(m[3]) <= 65535):
        raise ValueError("Luxriot adresi geçersiz (ör. 192.168.1.10:8080).")
    kul, sifre = str(v.get("kullanici") or "").strip(), str(v.get("sifre") or "")
    if not re.fullmatch(r"[^\"\\:\x00-\x1f]{1,64}", kul):
        raise ValueError("Luxriot kullanıcı adını yazın.")
    if len(sifre) > 128 or re.search(r"[\x00-\x1f]", sifre):
        raise ValueError("Luxriot şifresi geçersiz.")
    if not sifre:
        if not ayarlar.al("LUXRIOT_PASS"):
            raise ValueError("Luxriot şifresini yazın.")
        if (url, kul) != (ayarlar.al("LUXRIOT_URL").rstrip("/"), ayarlar.al("LUXRIOT_USER")):
            raise ValueError("Adres ya da kullanıcı değiştiği için şifreyi yeniden yazın.")
        sifre = ayarlar.al("LUXRIOT_PASS")
    return url, kul, sifre


def _kamera_alanlari(k, v, d):
    if "ad" in v:
        k["ad"] = _ad(v["ad"])
    if "taraf" in v:
        if v["taraf"] not in TARAFLAR:
            raise ValueError("Geçersiz yön.")
        k["taraf"] = v["taraf"]
        k.pop("yon", None)
    if "kapi" in v:
        if v["kapi"] not in (None, "") and not any(x["id"] == v["kapi"] for x in d["kapilar"]):
            raise ValueError("Kapı bulunamadı. Ek kameralar sadece Cihazlar'dan eklenen kapılara bağlanabilir "
                             "(ana kapı ana kameraya bağlıdır).")
        k["kapi"] = v["kapi"] or None
        for x in d["kameralar"]:           # bağ bire bir: kapının önceki kamerası varsa bağı kalkar
            if k["kapi"] and x is not k and x.get("kapi") == k["kapi"]:
                x["kapi"] = None
    if "etkin" in v:
        if not isinstance(v["etkin"], bool):
            raise ValueError("Geçersiz değer.")
        k["etkin"] = v["etkin"]
    if "calisma" in v:
        k["calisma"] = _calisma_dogrula(v["calisma"])
    if "cizgi" in v:
        k["cizgi"] = cizgi_dogrula(v["cizgi"])
        k["yon"] = yon_dogrula(v.get("yon"), k["cizgi"])      # yoksa (eski kayıt) taraf geçerli


def kamera_guncelle(v):
    d = oku()
    if v.get("id") == ANA:                 # ana kamerada görünen ad ve bağlantı değişir; çizgisi canli.py'de (data/canli/ayar.json)
        if set(v) - {"id", "ad", "kaynak", "rtsp", "luxriot", "calisma"}:
            raise ValueError("Ana kameranın sadece adı, bağlantısı ve çalışma şekli değiştirilebilir.")
        if "calisma" in v:
            _calisma_dogrula(v["calisma"])
        if "kaynak" in v:
            ana_baglanti(*baglanti_formdan(v, ANA))
        if "ad" in v:
            d["ana_ad"] = _ad(v["ad"])
        if "calisma" in v:
            d["ana_calisma"] = v["calisma"]
        if "ad" in v or "calisma" in v:
            _yaz(d)
        return ana_kamera()
    k = next((k for k in d["kameralar"] if k["id"] == v.get("id")), None)
    if k is None:
        raise ValueError("Kamera bulunamadı.")
    _kamera_alanlari(k, v, d)
    if "kaynak" in v:                      # bağlantı değişiyor
        _baglanti_yaz(k, *baglanti_formdan(v, k["id"]))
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
    kamera_sifre.sil(kid)


# ------------------------------------------------------------------ kapılar
def _kapi_yeri(d):
    if len(d["kapilar"]) >= EN_COK_KAPI:
        raise ValueError(f"En fazla {EN_COK_KAPI} kapı eklenebilir.")


def kapi_ekle(v):
    """HTTP isteğiyle açılan röle (kapi_http.py). Adres şifre içerebilir: yalnız şifreli dosyada durur."""
    d = oku()
    _kapi_yeri(d)
    url, yontem = kapi_http.dogrula(v.get("url"), v.get("yontem"))
    kayitli = [(kamera_sifre.al(k["id"]) or {}).get("url") for k in d["kapilar"] if k.get("tur") != "zkteco"]
    if url == ayarlar.al("KAPI_HTTP_URL") or url in kayitli:
        raise ValueError("Bu kapı adresi zaten ekli.")
    mod = v.get("mod") or "elle"
    if mod not in KAPI_MODLARI:
        raise ValueError("Geçersiz açma şekli.")
    k = {"id": "d" + secrets.token_hex(4), "ad": _ad(v.get("ad")), "yontem": yontem, "etkin": True, "mod": mod,
         "eklenme": _simdi()}
    kamera_sifre.kaydet(k["id"], {"url": url})
    d["kapilar"].append(k)
    _yaz(d)
    return k


def http_ayari(k):
    """HTTP kapısının (adres, yöntem) bilgisi."""
    b = kamera_sifre.al(k["id"])
    if not b:
        raise ValueError("Kapının açma adresi kayıtlı değil; kapıyı silip yeniden ekleyin.")
    return b["url"], k.get("yontem", "GET")


def _http_gorunen(kid):
    """Arayüze giden adres: şifre ve sorgu kısmı yok."""
    try:
        b = kamera_sifre.al(kid)
    except (ValueError, OSError):
        b = None
    return kapi_http.goster(b["url"]) if b else "adres okunamadı, kapıyı silip yeniden ekleyin"


# ---- ZKTeco kapıları: "tur": "zkteco"; doğrudan cihaza bağlanır (zkteco.py). Kayıtta model ve seri numarası
# durur; IP ve haberleşme şifresi yalnız şifreli dosyadadır (kamera_sifre.py, kapı kimliğiyle).
def zkteco_formdan(v):
    """Formdaki ZKTeco bilgilerini doğrular (cihaza bağlanmaz). Döner: (ip, şifre)."""
    d = oku()
    if len(d["kapilar"]) >= EN_COK_KAPI:
        raise ValueError(f"En fazla {EN_COK_KAPI} kapı eklenebilir.")
    _ad(v.get("ad"))
    try:
        ip = str(ipaddress.IPv4Address(str(v.get("ip") or "").strip()))
    except ValueError:
        raise ValueError("Cihazın IP adresi geçersiz (ör. 192.168.1.50).") from None
    sifre = str(v.get("sifre") or "").strip()
    if not re.fullmatch(r"[0-9]{0,9}", sifre):
        raise ValueError("Haberleşme şifresi yalnız rakamlardan oluşur.")
    return ip, sifre          # yazı olarak: baştaki sıfırlar da şifrenin parçası


def zkteco_ekle(v, ip, sifre, bilgi):
    """bilgi: zkteco.bilgi() sonucu. Yeni kapı her zaman yalnız elle açılır."""
    d = oku()
    if len(d["kapilar"]) >= EN_COK_KAPI:
        raise ValueError(f"En fazla {EN_COK_KAPI} kapı eklenebilir.")
    ayni = next((k for k in d["kapilar"] if k.get("seri") == bilgi["seri"]), None)
    if ayni:
        raise ValueError(f"Bu cihaz zaten ekli ({ayni['ad']}).")
    k = {"id": "z" + secrets.token_hex(4), "ad": _ad(v.get("ad")), "tur": "zkteco", "model": bilgi["model"], "seri": bilgi["seri"],
         "etkin": True, "mod": "elle", "denendi": False, "eklenme": _simdi()}
    kamera_sifre.kaydet(k["id"], {"ip": ip, "sifre": sifre})
    d["kapilar"].append(k)
    _yaz(d)
    return k


def zkteco_ayari(kid):
    b = kamera_sifre.al(kid)
    if not b:
        raise ValueError("Kapının bağlantı bilgisi kayıtlı değil; kapıyı silip yeniden ekleyin.")
    return b["ip"], b["sifre"]


def zkteco_denendi(kid):
    """Elle açma komutunu cihaz kabul etti: kapı artık "Otomatik" yapılabilir."""
    d = oku()
    k = next((k for k in d["kapilar"] if k["id"] == kid and k.get("tur") == "zkteco"), None)
    if k and not k.get("denendi"):
        k["denendi"] = True
        _yaz(d)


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
        if v["mod"] == "otomatik" and k.get("tur") == "zkteco" and not k.get("denendi"):
            raise ValueError("Önce kapının başındayken “Aç” düğmesiyle bir kez deneyin; sonra otomatik yapabilirsiniz.")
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
    kamera_sifre.sil(kid)                  # kapının bağlantı bilgisi


def ozet():
    """Arayüze giden liste: adreslerin yerine şifresiz gösterimleri ("adres")."""
    d = oku()
    for k in d["kapilar"]:
        if k.get("mod") not in KAPI_MODLARI:
            k["mod"] = "elle"
    kameralar = [dict(k, kaynak=k.get("kaynak", "luxriot"), calisma=calisma(k), rtsp=rtsp_gorunen(k["id"])) for k in [ana_kamera()] + d["kameralar"]]
    kameralar[0]["duz_metin"] = ayarlar.duz_metin("RTSP_SIFRE")
    kameralar[0]["adres"] = kamera.goster(kamera.ana()) if kameralar[0]["kaynak"] == "adres" else None
    http = ayarlar.al("KAPI_SISTEMI").strip().lower() == "http"
    kapilar = [dict(ana_kapi(), adres=kapi_http.goster(ayarlar.al("KAPI_HTTP_URL")) if http else None)]
    kapilar += [dict(k, adres=None if k.get("tur") == "zkteco" else _http_gorunen(k["id"])) for k in d["kapilar"]]
    b = ayarlar.al("FACEID_ILGI_BOLGE").replace(" ", "")
    kameralar[0]["bolge"] = [int(x) for x in b.split(",")] if b else None
    return {"kameralar": kameralar, "luxriot": luxriot_ozet(), "saklama": saklama_ozet(), "sorun": ayarlar.GUVENLI_SORUN["metin"], "kapilar": kapilar,
            "taraflar": list(TARAFLAR), "en_cok_kamera": EN_COK_KAMERA, "en_cok_kapi": EN_COK_KAPI}
