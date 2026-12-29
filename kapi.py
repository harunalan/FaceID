"""Kapı tetiği — güvenlik kilitleri burada, tek yerde.

Kurallar:
  1. Ana kameranın tetiği SADECE ana kapıya (.env KAPI_*) gider; adres arayüzden ya da istekten alınmaz.
  2. Bir tetikten sonra BEKLEME_SN boyunca kapıya yeni tetik gönderilmez: başka bir yetkili kişi, elle açma ve
     başarısız denemeler dahil (yan yana gelen iki kişide kapı iki kez açılmasın).
  3. Tetik, kişi çizgiyi giriş yönünde geçince ve kayıtlı bir kişi olarak tanınınca gönderilir.
Ek kilitler: kişinin bu kapıya yetkisi olmalı (yetki.karar: o kapı için kişiye özel ayar, yoksa departmanı ve saati);
sadece çalışma takviminde (takvim.py; elle açma takvimden bağımsız); mod "aktif" değilse kapıya hiçbir şey gönderilmez;
yetki/takvim/ana anahtar dosyası okunamıyorsa ya da görüntü çok eskiyse (KAPI_ESKI_KARE_SN) otomatik açılmaz.
Her karar data/kapi/tetik.jsonl'a yazılır.

Mod (data/kapi/ayar.json -> "mod"): "kapali" | "deneme" (varsayılan, yalnız kayıt) | "aktif". Mod bütün otomatik
kapılarda geçerlidir. Ana kapı ayrıca .env KAPI_SISTEMI=http ister.
"""
import json
import threading
import time
from datetime import datetime
from pathlib import Path

import ayarlar
import kapi_http
import takvim
import yetki

KAPI = ayarlar.al("KAPI_ADI")
SISTEM = ayarlar.al("KAPI_SISTEMI").strip().lower()
if SISTEM not in ("yok", "http"):
    raise ValueError(f".env: KAPI_SISTEMI yok ya da http olmalı (şu an: {SISTEM!r})")
if SISTEM == "http":                               # yazım hatası kapı başında değil, açılışta görülsün
    kapi_http.dogrula(ayarlar.al("KAPI_HTTP_URL", zorunlu=True), ayarlar.al("KAPI_HTTP_YONTEM"))
    kapi_http.basliklar(ayarlar.al("KAPI_HTTP_BASLIK"))
HAZIR = SISTEM == "http"                         # ana kapı bağlı mı
BEKLEME_SN = ayarlar.ondalik("KAPI_BEKLEME_SN")    # tetikten sonra kapıya yeni tetik yok (.env)
MIN_GUVEN = ayarlar.tamsayi("KAPI_MIN_GUVEN")      # otomatik açma için en az bu kadar % güven (.env)
if not 1 <= BEKLEME_SN <= 600 or not 50 <= MIN_GUVEN <= 99:
    raise ValueError(".env: KAPI_BEKLEME_SN 1-600, KAPI_MIN_GUVEN 50-99 arasında olmalı")
ESKI_KARE_SN = ayarlar.ondalik("KAPI_ESKI_KARE_SN")  # karar anında görüntü bundan daha gerideyse otomatik açma yok
if not 0.5 <= ESKI_KARE_SN <= 10:
    raise ValueError(".env: KAPI_ESKI_KARE_SN 0.5-10 arasında olmalı")
KOMUT_OMUR_SN = ESKI_KARE_SN + 3   # önceki komutun bitmesini bekleyen tetik: kareden bu kadar sonra artık gönderilmez
KLASOR = Path("data/kapi")
AYAR = KLASOR / "ayar.json"
GUNLUK = KLASOR / "tetik.jsonl"
MODLAR = ("kapali", "deneme", "aktif")

_kilit = threading.Lock()        # eşik ayarları

# Ana anahtar (arayüzün en üstü, data/canli/ayar.json -> sistem_acik): kapalıyken hiçbir kapıya istek gönderilmez
# (otomatik tetik, elle "Aç" ve ek kapılar dahil).
SISTEM_AYAR = Path("data/canli/ayar.json")
KAPALI_NEDEN = "FaceID kapalı: kapıya istek gönderilmedi"


def sistem_acik():
    """Dosya hiç yoksa açık (yeni kurulum, canli.py ile aynı); var ama okunamıyorsa KAPALI sayılır."""
    a, sorun = ayarlar.json_oku(SISTEM_AYAR)
    return not sorun and a.get("sistem_acik", True) is not False


def _kapali_neden():
    sorun = ayarlar.json_oku(SISTEM_AYAR)[1]
    return f"{SISTEM_AYAR.as_posix()} okunamıyor: {sorun}" if sorun else KAPALI_NEDEN


def uyarilar():
    """Arayüzün üstünde gösterilen, kapının otomatik açılmasını durduran ayar sorunları."""
    L = yetki.sorunlar()
    sorun = ayarlar.json_oku(SISTEM_AYAR)[1]
    if sorun:
        L.append(f"{SISTEM_AYAR.as_posix()} okunamıyor: {sorun}")
    sorun = ayarlar.json_oku(AYAR)[1]
    if sorun:
        L.append(f"{AYAR.as_posix()} okunamıyor: {sorun} (deneme modunda çalışıyor)")
    return [m + ". Kapı otomatik açılmıyor." for m in L]



def acilabilir():
    """Komut gönderilebilecek en az bir kapı var mı (ana kapı ya da Cihazlar'dan eklenen)?"""
    if HAZIR:
        return True
    import cihazlar
    return bool(cihazlar.oku()["kapilar"])


def ayar():
    a, _ = ayarlar.json_oku(AYAR)
    if a.get("mod") not in MODLAR or (a["mod"] == "aktif" and not acilabilir()):
        a["mod"] = "deneme"
    return a


BEKLEME_ARALIK, GUVEN_ARALIK = (1, 600), (50, 99)


def _esik_uygula():
    """Arayüzden ayarlanan tetik arası süre / doğruluk eşiği (data/kapi/ayar.json) .env değerlerinin yerine geçer."""
    global BEKLEME_SN, MIN_GUVEN
    a = ayar()
    b, g = a.get("bekleme_sn"), a.get("min_guven")
    if isinstance(b, (int, float)) and BEKLEME_ARALIK[0] <= b <= BEKLEME_ARALIK[1]:
        BEKLEME_SN = float(b)
    if isinstance(g, int) and GUVEN_ARALIK[0] <= g <= GUVEN_ARALIK[1]:
        MIN_GUVEN = g


def esik_ayarla(bekleme_sn=None, min_guven=None):
    """Arayüzdeki − / + düğmeleri. Değer hemen geçerli olur ve kalıcıdır (yeniden başlatmada korunur)."""
    global BEKLEME_SN, MIN_GUVEN
    a = ayar()
    if bekleme_sn is not None:
        if not isinstance(bekleme_sn, (int, float)) or isinstance(bekleme_sn, bool) or not BEKLEME_ARALIK[0] <= bekleme_sn <= BEKLEME_ARALIK[1]:
            raise ValueError(f"Tetik arası süre {BEKLEME_ARALIK[0]}-{BEKLEME_ARALIK[1]} sn olmalı.")
        a["bekleme_sn"] = float(bekleme_sn)
    if min_guven is not None:
        if not isinstance(min_guven, int) or isinstance(min_guven, bool) or not GUVEN_ARALIK[0] <= min_guven <= GUVEN_ARALIK[1]:
            raise ValueError(f"Doğruluk eşiği %{GUVEN_ARALIK[0]}-%{GUVEN_ARALIK[1]} olmalı.")
        a["min_guven"] = min_guven
    a["esik_degisti"] = datetime.now().isoformat(timespec="seconds")
    KLASOR.mkdir(parents=True, exist_ok=True)
    gecici = AYAR.with_suffix(".tmp")
    gecici.write_text(json.dumps(a, ensure_ascii=False), encoding="utf-8")
    gecici.replace(AYAR)
    with _kilit:
        if bekleme_sn is not None:
            BEKLEME_SN = float(bekleme_sn)
        if min_guven is not None:
            MIN_GUVEN = min_guven
    return {"bekleme_sn": BEKLEME_SN, "min_guven": MIN_GUVEN}


def mod_ayarla(mod):
    """Arayüzdeki açma/kapama anahtarı. "aktif" sadece kapı donanımı ayarlıysa seçilebilir."""
    if mod not in MODLAR:
        raise ValueError("Geçersiz mod.")
    if mod == "aktif" and not acilabilir():
        raise ValueError("Bağlı kapı yok: önce Cihazlar sayfasından kapı ekleyin ya da .env dosyasında ana kapıyı ayarlayın.")
    a = ayar()
    a.update(mod=mod, degisti=datetime.now().isoformat(timespec="seconds"))
    KLASOR.mkdir(parents=True, exist_ok=True)
    gecici = AYAR.with_suffix(".tmp")
    gecici.write_text(json.dumps(a, ensure_ascii=False), encoding="utf-8")
    gecici.replace(AYAR)
    return {"mod": mod}


_esik_uygula()      # açılışta arayüzden kaydedilmiş eşikleri yükle


def _gunluge_yaz(kayit):
    KLASOR.mkdir(parents=True, exist_ok=True)
    with open(GUNLUK, "a", encoding="utf-8") as f:
        f.write(json.dumps(kayit, ensure_ascii=False) + "\n")


def aciklama():
    return kapi_http.goster(ayarlar.al("KAPI_HTTP_URL")) if HAZIR else "kapı bağlı değil, yalnız kayıt"


def _ana_kapi_ac():
    if not sistem_acik():                                # ana anahtar kapalı: istek gönderme
        raise PermissionError(_kapali_neden())
    if not HAZIR:
        raise PermissionError("kapı bağlı değil (.env KAPI_SISTEMI)")
    return kapi_http.ac(ayarlar.al("KAPI_HTTP_URL"), ayarlar.al("KAPI_HTTP_YONTEM"), ayarlar.al("KAPI_HTTP_BASLIK"),
                        ayarlar.al("KAPI_HTTP_GOVDE"))


class _Sira:
    """Bir kapının tek bekleme kilidi: kim için gitmiş olursa olsun son komuttan BEKLEME_SN geçmeden yeni komut gitmez."""

    def __init__(self):
        self.kilit = threading.Lock()
        self.son = -1e9                              # kapının son komutu (time.monotonic())

    def gonder(self, kayit, komut, gercek=True, kare_t=None):
        """komut(): isteği gönderir, {"yanit": ...} döner, hatada istisna. kayit'e durum/neden yazar."""
        simdi = time.monotonic()                     # kilitten önce: komut sürerken gelen ikinci kişi de beklemeye takılır
        with self.kilit:
            gecen = simdi - self.son
            if gecen < BEKLEME_SN:
                kayit.update(durum="bekleme", neden=f"kapı için son komuttan {max(gecen, 0):.1f} sn geçti (en az {BEKLEME_SN:g} sn)")
                return
            if kare_t is not None and time.time() - kare_t > KOMUT_OMUR_SN:
                kayit.update(durum="eski_goruntu", neden=f"sıra gelince görüntü {time.time() - kare_t:.1f} sn eskiydi "
                                                         f"(en çok {KOMUT_OMUR_SN:g} sn)")
                return
            self.son = time.monotonic()              # başarısız denemede de beklenir
            if not gercek:
                kayit.update(durum="deneme", neden="deneme modu: kapıya gönderilmedi")
                return
            try:
                yanit = komut()["yanit"]
                kayit.update(durum="gonderildi", neden="kapı yanıtı: " + yanit)
            except Exception as e:                       # noqa: BLE001
                kayit.update(durum="hata", neden=str(e) if e.__class__.__name__ == "ZkHata" else f"{e.__class__.__name__}: {e}")


_sira = _Sira()                  # ana kapı


def _ana_kapi_acar():
    import cihazlar
    return cihazlar.ana_kamera()["calisma"] == "kapi"


def tetikle(isim, skor, kapi=KAPI, olay_t=None, kaynak="otomatik", guven=None, kare_t=None, kullanici=None):
    """Kişi çizgiyi geçti ve tanındı (kaynak="otomatik") ya da arayüzden "Kapıyı aç"a basıldı (kaynak="elle"):
    kurallara uyuyorsa kapıyı aç. Elle açmada da tek kapı ve bekleme kilidi geçerlidir.
    kare_t: kararın verildiği karenin zamanı (eski görüntü kontrolü). Döner: {"durum", "neden", ...}."""
    a = ayar()
    kayit = {"zaman": datetime.now().isoformat(timespec="milliseconds"), "kapi": kapi, "isim": isim,
             "skor": skor, "guven": guven, "mod": a["mod"], "kaynak": kaynak}
    if kullanici:
        kayit["kullanici"] = str(kullanici)[:32]         # elle açan arayüz kullanıcısı
    if kapi != KAPI:
        kayit.update(durum="reddedildi", neden="izinsiz kapı")
    elif not sistem_acik():
        kayit.update(durum="sistem_kapali", neden=_kapali_neden())
    elif not isim and kaynak != "elle":
        kayit.update(durum="reddedildi", neden="kişi tanınmadı")
    elif kaynak != "elle" and not _ana_kapi_acar():
        kayit.update(durum="kapali", neden="kameranın çalışma ayarı kapı açmıyor")
    elif kaynak != "elle" and (guven is None or guven < MIN_GUVEN):
        kayit.update(durum="dusuk_guven", neden=f"tanıma zayıf: skor {skor} (kapı eşiği %{MIN_GUVEN})")
    elif kaynak != "elle" and not (k := yetki.karar(isim, yetki.ANA_KAPI))[0]:
        kayit.update(durum=k[1], neden=k[2])
    elif a["mod"] == "kapali":
        kayit.update(durum="kapali", neden="tetik kapalı")
    elif not HAZIR:
        kayit.update(durum="kapali", neden="ana kapı bağlı değil (.env KAPI_SISTEMI)")
    else:
        _sira.gonder(kayit, _ana_kapi_ac, gercek=a["mod"] == "aktif", kare_t=kare_t)
    if olay_t:
        kayit["gecikme_sn"] = round(time.time() - olay_t, 2)
    _gunluge_yaz(kayit)
    return {k: kayit[k] for k in ("durum", "neden", "zaman", "kaynak")}


# ---------------------------------------------------------------- ek kapılar (Cihazlar sayfasında eklenenler)
# Elle (her kapı): arayüzdeki onaylı "Aç" düğmesi -> elle_ac. Kilitler:
#   1. elle_ac yüz tanıma iş parçacıklarından (canli-*, kapi-tetik) çağrılırsa reddeder.
#   2. Kapı Cihazlar kaydında olmalı ve açık (etkin) olmalı; adres sadece o kayıttan gelir.
#   3. ZKTeco kapısında (tur "zkteco") cihazın seri numarası kayıttakiyle aynı olmalı (zkteco.kapi_ac).
#   4. Kapı başına BEKLEME_SN (başarısız denemeler dahil); her istek tetik.jsonl'a yazılır.
# Otomatik (sadece "mod": "otomatik" kapılar) -> otomatik_ac. Ek kilitler:
#   5. Çağıran kamera kayıtta bu kapıya bağlı olmalı (ana kamera ek kapı açamaz, ana kapının yolu tetikle).
#   6. Kişi tanınmış, güven >= MIN_GUVEN, kişinin bu kapıya yetkisi var (yetki.py), kişi takvimi uygun.
#   7. Genel kapı modu (Canlı sayfasındaki anahtar) ortak: kapalı -> hiçbiri, deneme -> sadece günlük.
_ek_sira = {}                    # kapı id -> _Sira
_OTOMATIK_IPLIKLER = ("canli", "kapi-tetik")


def _ek_bekleme_ve_gonder(k, kayit, gercek=True, kare_t=None):
    """Ek kapının bekleme kilidi; geçerse (gercek ise) isteği gönderir. kayit'e durum/neden yazar."""
    if not sistem_acik():
        kayit.update(durum="sistem_kapali", neden=_kapali_neden())
        return

    def komut():
        import cihazlar
        if k.get("tur") == "zkteco":
            import zkteco
            return zkteco.kapi_ac(*cihazlar.zkteco_ayari(k["id"]), k.get("seri"))
        return kapi_http.ac(*cihazlar.http_ayari(k))
    _ek_sira.setdefault(k["id"], _Sira()).gonder(kayit, komut, gercek=gercek, kare_t=kare_t)


def elle_ac(kapi_id, onay=False, kullanici=None):
    """Arayüzdeki "Aç" düğmesi. kapi_id "ana_kapi" ise ana kapının kendi yolu (mod + bekleme kilitleri) kullanılır."""
    if onay is not True:
        raise ValueError("Onay gerekli.")
    if kapi_id in (None, "", yetki.ANA_KAPI):
        return tetikle(None, None, kaynak="elle", kullanici=kullanici)
    if threading.current_thread().name.startswith(_OTOMATIK_IPLIKLER):
        raise PermissionError("elle açma yüz tanımadan çağrılamaz")
    import cihazlar
    k = cihazlar.kapi_bul(kapi_id)
    kayit = {"zaman": datetime.now().isoformat(timespec="milliseconds"), "kapi": k["ad"] if k else str(kapi_id)[:40],
             "kapi_id": str(kapi_id)[:40], "isim": None, "skor": None, "mod": "elle", "kaynak": "elle"}
    if kullanici:
        kayit["kullanici"] = str(kullanici)[:32]
    if k is None:
        kayit.update(durum="reddedildi", neden="kapı kayıtlı değil")
    elif not k.get("etkin"):
        kayit.update(durum="kapali", neden="kapı Cihazlar sayfasında kapalı")
    else:
        _ek_bekleme_ve_gonder(k, kayit)
    _gunluge_yaz(kayit)
    return {x: kayit[x] for x in ("durum", "neden", "zaman", "kaynak", "kapi")}


def otomatik_ac(kapi_id, kamera_id, isim, skor, guven=None, olay_t=None, kare_t=None):
    """Ek kameradan tanınan kişi çizgiyi geçti: kapı "otomatik" ise ve kişi yetkiliyse bağlı kapıyı aç."""
    import cihazlar
    a = ayar()
    k = cihazlar.kapi_bul(kapi_id)
    kam = cihazlar.kamera_bul(kamera_id)
    kayit = {"zaman": datetime.now().isoformat(timespec="milliseconds"), "kapi": k["ad"] if k else str(kapi_id)[:40],
             "kapi_id": str(kapi_id)[:40], "kamera": str(kamera_id)[:40], "isim": isim, "skor": skor, "guven": guven,
             "mod": a["mod"], "kaynak": "otomatik"}
    if k is None:
        kayit.update(durum="reddedildi", neden="kapı kayıtlı değil")
    elif kam is None or kam.get("ana") or kam.get("kapi") != k["id"]:
        kayit.update(durum="reddedildi", neden="kamera bu kapıya bağlı değil")
    elif cihazlar.calisma(kam) != "kapi":
        kayit.update(durum="kapali", neden="kameranın çalışma ayarı kapı açmıyor")
    elif k.get("mod") != "otomatik":
        kayit.update(durum="reddedildi", neden="kapı sadece elle açılır")
    elif not k.get("etkin") or not kam.get("etkin"):
        kayit.update(durum="kapali", neden="kapı ya da kamera Cihazlar sayfasında kapalı")
    elif not isim:
        kayit.update(durum="reddedildi", neden="kişi tanınmadı")
    elif guven is None or guven < MIN_GUVEN:
        kayit.update(durum="dusuk_guven", neden=f"tanıma zayıf: skor {skor} (kapı eşiği %{MIN_GUVEN})")
    elif not (kr := yetki.karar(isim, k["id"]))[0]:
        kayit.update(durum=kr[1], neden=kr[2])
    elif a["mod"] == "kapali":
        kayit.update(durum="kapali", neden="tetik kapalı")
    else:
        _ek_bekleme_ve_gonder(k, kayit, gercek=a["mod"] == "aktif", kare_t=kare_t)
    if olay_t:
        kayit["gecikme_sn"] = round(time.time() - olay_t, 2)
    _gunluge_yaz(kayit)
    return {x: kayit[x] for x in ("durum", "neden", "zaman", "kaynak", "kapi")}


def son_kayitlar(n=50):
    if not GUNLUK.exists():
        return []
    return [json.loads(s) for s in GUNLUK.read_text(encoding="utf-8").splitlines()[-n:]][::-1]
