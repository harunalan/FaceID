"""Kayıt saklama sınırı (KVKK): giriş geçmişi, fotoğraf, video ve günlükler en fazla FACEID_KAYIT_GUN (30) gün tutulur.

Süresi dolunca silinenler:
- Canlı giriş kayıtları (data/canli/olaylar.json satırları), yüz fotoğrafları, videolar, yüz imzaları (canli.py çağırır).
- Video arşivinden çıkarılan günler (data/tani/<gün>): tüm yüz fotoğrafları ve gün sayfası. Kayıtlı kişiye
  işaretlenmemiş geçişlerin yüz imzaları da silinir.
- Günlük dosyaları (data/log/*_<gün>.log), güvenlik denetim kaydı ve kapı kayıtları (satır satır).

Süresi dolunca da KALANLAR (tanıma bunlarla çalışır, kişi kayıtlıyken gereklidir):
- Kayıtlı kişilerin yüz şablonu: sayısal yüz imzaları (fotoğraf değil). Canlı örnekler için yalnızca şablonun
  ihtiyacı olan en az bilgi (kimlik, zaman, kişi, skor) data/sablon/ornekler.json'a taşınır; kişi silinince gider.
- Kişi başına tek profil fotoğrafı (Kişiler sayfasındaki kapak).
"""
import json
import re
import shutil
import time
from datetime import date, datetime
from pathlib import Path

import ayarlar
import birlestir

KAYIT_GUN = min(30, max(1, ayarlar.tamsayi("FACEID_KAYIT_GUN")))   # üst sınır 30 gün (kontrol.py da denetler)
LOG = Path("data/log")
IMZA_ALANLARI = ("imza", "k224", "en_iyi", "kisi_dosya", "birlesik_dosya", "net")
_GUN = re.compile(r"\d{4}-\d{2}-\d{2}")


def sinir(simdi=None):
    """Bu zamandan (epoch sn) eski kayıtlar silinir."""
    return (simdi or time.time()) - KAYIT_GUN * 86400


def _yaz(yol, d):
    t = yol.with_suffix(yol.suffix + ".tmp")
    t.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
    t.replace(yol)


def _gun(ad):
    """'2030-01-31' -> date; değilse None."""
    if not _GUN.fullmatch(ad):
        return None
    try:
        return date.fromisoformat(ad)
    except ValueError:
        return None


# ------------------------------------------------------------------ video arşivi (data/tani/<gün>)
def _kapaklar(kisiler, etiket):
    """Kayıtlı kişi başına profil fotoğrafı olarak gösterilen arşiv geçişi (galeri.durum ile aynı seçim)."""
    d = birlestir.oku(birlestir.KOK / "gecisler.json", {"gecisler": []})
    g, eski = d["gecisler"], d.get("kapaklar", {})
    tut = set()
    for k in kisiler:
        kendi_eski = [a for a in eski if etiket.get(a) == k["isim"]]       # süresi dolmuş, saklanan profil resmi
        if k.get("kapak") in kendi_eski:
            tut.add(k["kapak"])
            continue
        benim = [x for x in g if x.get("etiket") == k["isim"] and x.get("resim")]
        kapak = next((x for x in benim if x["anahtar"] == k.get("kapak")), None)
        en_iyi = kapak or (max(benim, key=lambda x: (x.get("gen", 0), x.get("kullanilan", 0))) if benim else None)
        if en_iyi:
            tut.add(en_iyi["anahtar"])
        elif kendi_eski:
            tut.add(kendi_eski[0])
    return tut


def arsiv_buda(simdi=None):
    """Süresi dolan arşiv günlerinde fotoğrafları siler; kayıtlı kişilerin imzaları kalır. Döner: işlenen geçiş sayısı."""
    son_gun = datetime.fromtimestamp(sinir(simdi)).date()
    kok = birlestir.KOK
    if not kok.is_dir():
        return 0
    etiket = birlestir.oku(birlestir.ETIKETLER, {})
    kisiler = birlestir.oku(birlestir.KISILER, {"kisiler": []})["kisiler"]
    kayitli = {k["isim"] for k in kisiler}
    kapak = _kapaklar(kisiler, etiket)
    sayi = 0
    for d in sorted(kok.iterdir()):
        g = _gun(d.name)
        if g is None or g >= son_gun or not d.is_dir() or d.is_symlink():
            continue
        iz_yol = d / "izler.json"
        izler = birlestir.oku(iz_yol, None)
        if not isinstance(izler, dict):
            continue
        degisti = False
        for z in izler.get("izler", []):
            if z.get("silindi"):
                continue
            i = int(z["id"])
            anahtar = f"{d.name}#{i}"
            on = d / "gecis" / f"iz{i:04d}.json"
            bilgi = birlestir.oku(on, {}) if on.exists() else {}
            silinecek = [f"yuz/iz{i:04d}_*", f"kisi/iz{i:04d}.*"]
            if etiket.get(anahtar) in kayitli:
                # kayıtlı kişinin örneği: imzalar kalır, fotoğraflar gider (kapak fotoğrafı hariç)
                if anahtar not in kapak:
                    silinecek += [f"gecis/iz{i:04d}.png", f"gecis/iz{i:04d}_*"]
                if bilgi:
                    yeni = dict(bilgi, gorsel_silindi=True, kareler=[])
                    if anahtar not in kapak:
                        yeni["resim"] = None
                        yeni.pop("onarim", None)
                    if yeni != bilgi:
                        _yaz(on, yeni)
                        degisti = True
                        sayi += 1
            else:
                # kayıtlı kişiye ait olmayan geçiş: fotoğraf ve imza dahil hepsi
                silinecek += [f"gecis/iz{i:04d}.png", f"gecis/iz{i:04d}_*"]
                if on.parent.is_dir():
                    _yaz(on, {k: bilgi.get(k) for k in ("model", "surum", "id", "ilk_t", "son_t")}
                         | {"yeterli": False, "silindi": True, "gorsel": bilgi.get("gorsel")})
                for k in IMZA_ALANLARI:
                    z.pop(k, None)
                z["silindi"] = True
                degisti = True
                sayi += 1
            for desen in silinecek:
                for f in d.glob(desen):
                    if f.is_file():
                        f.unlink(missing_ok=True)
        if degisti:
            _yaz(iz_yol, izler)       # değişiklik tarihi: birlestir önbelleği bu günü yeniden okur
        (d / "index.html").unlink(missing_ok=True)
    return sayi


# ------------------------------------------------------------------ günlük ve kayıt dosyaları
def _satir_buda(yol, alan, sinir_t):
    """JSON satırlı kayıtta zamanı sınırdan eski satırları atar. Döner: atılan satır sayısı."""
    if not yol.exists():
        return 0
    satirlar = yol.read_text(encoding="utf-8").splitlines()
    kalan = []
    for s in satirlar:
        try:
            t = datetime.fromisoformat(json.loads(s)[alan]).timestamp()
        except (ValueError, KeyError, TypeError):
            t = None
        if t is None or t >= sinir_t:            # okunamayan satır silinmez
            kalan.append(s)
    if len(kalan) == len(satirlar):
        return 0
    if kalan:
        gecici = yol.with_suffix(yol.suffix + ".tmp")
        gecici.write_text("".join(s + "\n" for s in kalan), encoding="utf-8")
        gecici.replace(yol)
    else:
        yol.unlink(missing_ok=True)
    return len(satirlar) - len(kalan)


def _tarihli_satir_buda(yol, son_gun):
    """Satır başında tarih olan düz metin günlükte eski satırları atar (tarihsiz satır kalır)."""
    if not yol.exists():
        return 0
    satirlar = yol.read_text(encoding="utf-8-sig").splitlines()
    kalan = [x for x in satirlar if (g := _gun(x[:10])) is None or g >= son_gun]
    if len(kalan) == len(satirlar):
        return 0
    gecici = yol.with_suffix(yol.suffix + ".tmp")
    gecici.write_text("".join(x + "\n" for x in kalan), encoding="utf-8-sig")
    gecici.replace(yol)
    return len(satirlar) - len(kalan)


def kayitlari_buda(simdi=None):
    """Günlük dosyaları, güvenlik denetim kaydı ve kapı kaydı. Döner: (silinen dosya, atılan satır)."""
    s = sinir(simdi)
    son_gun = datetime.fromtimestamp(s).date()
    dosya = satir = 0
    if LOG.is_dir():
        for f in LOG.glob("*.log"):
            m = re.search(r"_(\d{4}-\d{2}-\d{2})\.log$", f.name)              # canli_/arsiv_<gün>.log
            c = re.fullmatch(r"cokme_(\d{4})(\d{2})(\d{2})_\d{6}\.log", f.name)   # izle.ps1 çökme kopyası
            g = _gun(m.group(1)) if m else _gun("-".join(c.groups())) if c else None
            if g is not None and g < son_gun:
                f.unlink(missing_ok=True)
                dosya += 1
        satir += _tarihli_satir_buda(LOG / "izle.log", son_gun)      # izleyici günlüğü: "YYYY-MM-DD HH:MM:SS ..."
    import guvenlik
    import kapi
    with guvenlik._kilit:
        for yol in (guvenlik.DENETIM, guvenlik.DENETIM.with_name(guvenlik.DENETIM.name + ".1")):
            satir += _satir_buda(yol, "zaman", s)
    with kapi._kilit:
        satir += _satir_buda(kapi.GUNLUK, "zaman", s)
    return dosya, satir


# ------------------------------------------------------------------ canlı klasördeki sahipsiz dosyalar
def yetimleri_sil(klasor, bilinen, resimler, simdi=None):
    """Hiçbir kayda bağlı olmayan ve süresi dolmuş canlı dosyalar (imza, yüz, video). Döner: silinen sayı."""
    s = sinir(simdi)
    sayi = 0
    hedefler = [(klasor / "imza", lambda p: p.suffix == ".npy" and p.stem not in bilinen),
                (klasor / "yuz", lambda p: p.name not in resimler),
                (klasor / "klip", lambda p: p.name not in bilinen)]
    for yer, sahipsiz in hedefler:
        if not yer.is_dir():
            continue
        for p in yer.iterdir():
            try:
                if p.is_symlink() or not sahipsiz(p) or p.stat().st_mtime >= s:
                    continue
                if p.is_dir():
                    shutil.rmtree(p, ignore_errors=True)
                else:
                    p.unlink(missing_ok=True)
                sayi += 1
            except OSError:
                continue
    return sayi
