"""Kullanılmayacak işaretli geçişlerin yüz verisini kalıcı siler (KVKK: gereksiz biyometrik veri tutulmaz).

Silinenler (her geçiş için): yüz kırpıntıları (yuz/iz####_*), kişi resmi (kisi/iz####.jpg),
birleşik/netleştirilmiş yüz (gecis/iz####*), yüz imzaları (gecis/iz####.json ve izler.json içinde).
İşaret (etiketler.json'daki "kullanılmayacak") KALIR: geçiş bir daha gösterilmez, yeniden işlenmez.
Tam kareler (data/kareler) birden çok kişiyi içerdiği için buradan silinmez.

    py temizlik.py            # siler ve sayıyı yazar
"""
import json
import re
from datetime import date
from pathlib import Path

KOK = Path("data/tani")
ETIKETLER = Path("data/kayitli/etiketler.json")
KULLANILMAYACAK = "__kullanilmayacak__"
IMZA_ALANLARI = ("imza", "k224", "en_iyi", "kisi_dosya", "birlesik_dosya", "net")


def _yaz(yol, d):
    t = yol.with_suffix(".tmp")
    t.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
    t.replace(yol)


def silinecekler():
    """{gün: {iz id, ...}} : kullanılmayacak işaretli ve verisi hâlâ duran geçişler."""
    e = json.loads(ETIKETLER.read_text(encoding="utf-8")) if ETIKETLER.exists() else {}
    gunler = {}
    for anahtar, isim in e.items():
        if isim != KULLANILMAYACAK:
            continue
        if not isinstance(anahtar, str):
            continue
        gun, sep, no = anahtar.partition("#")
        if (not sep or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", gun)
                or not re.fullmatch(r"\d{1,9}", no)):
            continue
        try:
            if date.fromisoformat(gun).isoformat() != gun:
                continue
        except ValueError:
            continue
        kimlik = int(no)
        d = KOK / gun
        on = d / "gecis" / f"iz{kimlik:04d}.json"
        kok = KOK.resolve()
        # okumadan önce gerçek yolu çöz: uydurma anahtar ya da bağlantı data/ dışına çıkamasın
        try:
            if not d.resolve().is_relative_to(kok) or not on.resolve().is_relative_to(kok):
                continue
        except OSError:
            continue
        izler = d / "izler.json"
        try:
            izler_guvenli = izler.resolve().is_relative_to(kok)
        except OSError:
            izler_guvenli = False
        if (izler_guvenli and izler.exists() and on.exists() and not on.is_symlink()
                and not json.loads(on.read_text(encoding="utf-8")).get("silindi")):
            gunler.setdefault(gun, set()).add(kimlik)
    return gunler


def kullanilmayacaklari_sil():
    sayi = 0
    for gun, idler in silinecekler().items():
        d = KOK / gun
        for i in idler:
            for desen in (f"yuz/iz{i:04d}_*", f"kisi/iz{i:04d}.*", f"gecis/iz{i:04d}.png", f"gecis/iz{i:04d}_*"):
                for f in d.glob(desen):
                    f.unlink(missing_ok=True)
            on = d / "gecis" / f"iz{i:04d}.json"
            eski = json.loads(on.read_text(encoding="utf-8"))
            _yaz(on, {k: eski.get(k) for k in ("model", "surum", "id", "ilk_t", "son_t")}
                 | {"yeterli": False, "silindi": True, "gorsel": eski.get("gorsel")})
            sayi += 1
        iz_yol = d / "izler.json"
        izler = json.loads(iz_yol.read_text(encoding="utf-8"))
        for z in izler["izler"]:
            if z["id"] in idler:
                for k in IMZA_ALANLARI:
                    z.pop(k, None)
                z["silindi"] = True
        _yaz(iz_yol, izler)
    return sayi


if __name__ == "__main__":
    print(f"{kullanilmayacaklari_sil()} geçişin yüz verisi silindi")
