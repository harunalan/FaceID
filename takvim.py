"""Çalışma takvimi: sistem hangi gün/saatlerde çalışır, kime hangi gün/saatlerde kapı açılır.

data/takvim.json:
  {"genel":   [ [["08:00","18:00"]], ...7 gün (Pazartesi..Pazar) ],
   "kisiler": {"Ad Soyad": [ [["08:00","12:00"], ["13:00","17:00"]], [], ... 7 gün ]}}

- Genel takvim: canlı izleme (kamera, takip, yüz tanıma, otomatik kapı) sadece bu aralıklarda çalışır.
  Dosya yoksa .env'deki FACEID_CALISMA_BASLA/BITIS her gün için kullanılır (eski davranış).
- Kişi takvimi: kişinin kaydı YOKSA genel takvim içinde her zaman açılır. Kaydı VARSA otomatik kapı
  sadece kişinin aralıklarında açılır (genel takvim yine geçerlidir: sistem kapalıyken kimse tanınmaz).
  Boş gün = o gün o kişiye otomatik açılmaz. Elle "Kapıyı aç" takvimden bağımsızdır.
- Dosya var ama okunamıyorsa: sistem .env saatleriyle çalışır ama kimseye otomatik açılmaz (sorunlar()).
  Tek bir kişinin saatleri geçersizse yalnız o kişiye açılmaz (tüm günleri boş sayılır).
- Aralık [başla, bitiş): başlangıç dahil, bitiş hariç. Gece yarısını aşan aralık yok (24:00 bitiş olarak yazılabilir).
"""
import json
import re
import threading
import time
from datetime import datetime
from pathlib import Path

import ayarlar

DOSYA = Path("data/takvim.json")
GUNLER = ("Pazartesi", "Salı", "Çarşamba", "Perşembe", "Cuma", "Cumartesi", "Pazar")
EN_COK_ARALIK = 6
_SAAT = re.compile(r"([01]\d|2[0-3]):[0-5]\d|24:00")
_kilit = threading.Lock()
_onbellek = None
_sorun, _sorun_t = None, -1e9       # okunamayan dosya: neden ve son bakılan an (5 sn'de bir yeniden denenir)


def _varsayilan_genel():
    a = [ayarlar.saat("FACEID_CALISMA_BASLA"), ayarlar.saat("FACEID_CALISMA_BITIS")]
    return [[list(a)] for _ in GUNLER]


def hafta_dogrula(h):
    """7 günlük aralık listesini doğrular, sıralar ve döndürür. Hatalıysa ValueError."""
    if not isinstance(h, list) or len(h) != 7:
        raise ValueError("Takvim 7 günden oluşmalı.")
    sonuc = []
    for gi, gun in enumerate(h):
        if not isinstance(gun, list) or len(gun) > EN_COK_ARALIK:
            raise ValueError(f"{GUNLER[gi]}: en fazla {EN_COK_ARALIK} aralık olabilir.")
        araliklar = []
        for a in gun:
            if (not isinstance(a, (list, tuple)) or len(a) != 2
                    or not all(isinstance(s, str) and _SAAT.fullmatch(s) for s in a)):
                raise ValueError(f"{GUNLER[gi]}: saatler SS:DD biçiminde olmalı.")
            if a[0] == "24:00" or a[0] >= a[1]:
                raise ValueError(f"{GUNLER[gi]}: {a[0]}–{a[1]} geçersiz, başlangıç bitişten önce olmalı.")
            araliklar.append([a[0], a[1]])
        araliklar.sort()
        for x, y in zip(araliklar, araliklar[1:]):
            if y[0] < x[1]:
                raise ValueError(f"{GUNLER[gi]}: {x[0]}–{x[1]} ile {y[0]}–{y[1]} çakışıyor.")
        sonuc.append(araliklar)
    return sonuc


def tarih_dogrula(t):
    """Geçerlilik tarihleri {"bas": "2027-01-15" | None, "bit": ... | None}; iki gün de dahil. İkisi de boşsa None (süresiz)."""
    if t is None:
        return None
    if not isinstance(t, dict):
        raise ValueError("Tarih geçersiz.")
    sonuc = {}
    for a in ("bas", "bit"):
        v = t.get(a) or None
        if v is not None:
            try:
                if not isinstance(v, str) or datetime.strptime(v, "%Y-%m-%d").strftime("%Y-%m-%d") != v:
                    raise ValueError
            except ValueError:
                raise ValueError("Tarih geçersiz.") from None
        sonuc[a] = v
    if sonuc["bas"] and sonuc["bit"] and sonuc["bas"] > sonuc["bit"]:
        raise ValueError("Başlangıç tarihi bitiş tarihinden sonra olamaz.")
    return sonuc if sonuc["bas"] or sonuc["bit"] else None


def tarih_uygun(t, simdi):
    gun = simdi.strftime("%Y-%m-%d")
    return not t or ((not t["bas"] or t["bas"] <= gun) and (not t["bit"] or gun <= t["bit"]))


def oku(degistirilecek=False):
    global _onbellek, _sorun, _sorun_t
    with _kilit:
        if _onbellek is None and time.monotonic() - _sorun_t >= 5:
            d, _sorun = ayarlar.json_oku(DOSYA)
            genel = _varsayilan_genel()
            if "genel" in d:
                try:
                    genel = hafta_dogrula(d["genel"])
                except ValueError as e:
                    _sorun = f"genel takvim geçersiz ({e})"
            kisiler = d.get("kisiler") or {}
            if not isinstance(kisiler, dict):
                kisiler, _sorun = {}, "içeriği beklenen biçimde değil"
            temiz = {}
            for ad, h in kisiler.items():
                try:
                    temiz[ad] = hafta_dogrula(h)
                except ValueError:
                    temiz[ad] = [[] for _ in GUNLER]     # saatleri okunamayan kişiye hiçbir gün açılmaz
            if _sorun is None:
                _onbellek = {"genel": genel, "kisiler": temiz}
            else:
                _sorun_t = time.monotonic()
        if _onbellek is None:
            if degistirilecek:
                raise ValueError(f"{DOSYA.as_posix()} okunamıyor: {_sorun}. Dosya düzeltilmeden değişiklik yapılamaz.")
            return {"genel": _varsayilan_genel(), "kisiler": {}}
        return json.loads(json.dumps(_onbellek))


def sorunlar():
    oku()
    return [f"{DOSYA.as_posix()} okunamıyor: {_sorun}"] if _sorun and _onbellek is None else []


def _yaz(d):
    global _onbellek
    DOSYA.parent.mkdir(parents=True, exist_ok=True)
    gecici = DOSYA.with_suffix(".tmp")
    gecici.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
    gecici.replace(DOSYA)
    _onbellek = d


def _ici(hafta, simdi):
    s = simdi.strftime("%H:%M")
    return any(a <= s < b for a, b in hafta[simdi.weekday()])


def sistem_calisir(simdi=None):
    return _ici(oku()["genel"], simdi or datetime.now())


def kisi_izinli(isim, simdi=None):
    """Kişiye şu an otomatik kapı açılabilir mi (kişi takvimi). Takvimi olmayan kişi: her zaman."""
    if sorunlar():
        return False
    h = oku()["kisiler"].get(isim)
    return True if h is None else _ici(h, simdi or datetime.now())


def bugun_metin(hafta=None, simdi=None):
    simdi = simdi or datetime.now()
    gun = (hafta or oku()["genel"])[simdi.weekday()]
    return ", ".join(f"{a}–{b}" for a, b in gun) if gun else "bugün kapalı"


def sonraki_acilis(simdi=None):
    """Sistemin bir sonraki açılış anı, metin olarak ("bugün 08:00", "Pazartesi 08:00") ya da None."""
    simdi = simdi or datetime.now()
    genel, s = oku()["genel"], simdi.strftime("%H:%M")
    for i in range(8):
        gi = (simdi.weekday() + i) % 7
        for a, _ in genel[gi]:
            if i > 0 or a > s:
                return f"{'bugün' if i == 0 else 'yarın' if i == 1 else GUNLER[gi]} {a}"
    return None


def genel_ayarla(hafta):
    d = oku(degistirilecek=True)
    d["genel"] = hafta_dogrula(hafta)
    with _kilit:
        _yaz(d)
    return d


def kisi_ayarla(isim, hafta):
    """hafta=None: kişinin özel takvimi kaldırılır (sistem açıkken her zaman açılır)."""
    d = oku(degistirilecek=True)
    if hafta is None:
        d["kisiler"].pop(isim, None)
    else:
        d["kisiler"][isim] = hafta_dogrula(hafta)
    with _kilit:
        _yaz(d)
    return d


def kisi_adlandir(eski, yeni):
    d = oku(degistirilecek=True)
    if eski in d["kisiler"]:
        d["kisiler"][yeni] = d["kisiler"].pop(eski)
        with _kilit:
            _yaz(d)


def kisi_sil(isim):
    d = oku(degistirilecek=True)
    if d["kisiler"].pop(isim, None) is not None:
        with _kilit:
            _yaz(d)
