"""Kişi × kapı geçiş yetkisi (arayüzde "Yetkiler" sayfası ve kişi sayfasındaki "Kapı yetkileri").

data/yetki.json:
  {"kapilar": {"ana_kapi": {"herkes": true,  "istisna": ["Ad Soyad", ...]},
               "d81b2c4e0":     {"herkes": false, "istisna": ["Ad Soyad", ...]}}}

   "kisiler": {"Ad Soyad": {"ana_kapi": {"tur": "saat", "hafta": [7 gün, takvim.py biçimi]}, "d81b2c4e0": {"tur": "yasak"}}}}

Karar sırası: kişinin o kapı için kendi ayarı varsa YALNIZ o geçerlidir, yoksa departmanı (gruplar.json).
  - "kisiler" kaydı: "hep" = sistem çalışırken her zaman, "saat" = yalnız o gün ve saatler, "yasak" = departmanı izin verse de giremez.
    "hep" ve "saat" kaydında isteğe bağlı "tarih": {"bas", "bit"}: bu günlerin dışında kişi o kapıya giremez
    (departmanına da bakılmaz).
  - kaydı yoksa aşağıdaki kapı kuralı (herkes/istisna) + kişinin takvim.py'deki eski saatleri kişiye özel ayar sayılır.

Kural: izinli = herkes XOR (isim istisna listesinde).
  - "herkes": true  -> istisna listesi = bu kapıya GİREMEYENLER
  - "herkes": false -> istisna listesi = bu kapıya GİREBİLENLER
Kaydı olmayan kapıda kimsenin yetkisi yoktur.
Yeni eklenen kişi hiçbir kapıya giremez, yetki ayrıca verilir. Yetkiler > Kapılar'daki kutuyla kapı başına değiştirilebilir.

Dosyalardan biri (yetki.json, gruplar.json, takvim.json) var ama okunamıyorsa kimseye otomatik açılmaz (sorunlar()) ve
dosya düzelene kadar yetki değiştirilemez: boş sanılıp üzerine yazılmasın.

Yetki SADECE otomatik (yüz tanıma) açmada uygulanır; elle "Aç" düğmesi operatörün kararıdır.
"""
import json
import threading
from pathlib import Path

import ayarlar

DOSYA = Path("data/yetki.json")
ANA_KAPI = "ana_kapi"
_kilit = threading.Lock()


def _varsayilan(kapi_id):
    return {"herkes": False, "istisna": []}


def _dosya_oku(yol, degistirilecek=False):
    with _kilit:
        d, sorun = ayarlar.json_oku(yol)
    if sorun and degistirilecek:
        raise ValueError(f"{yol.as_posix()} okunamıyor: {sorun}. Dosya düzeltilmeden değişiklik yapılamaz.")
    return d


def sorunlar():
    """Okunamayan yetki/takvim dosyaları: [metin]. Boş değilse otomatik açma durur."""
    import takvim
    L = []
    for yol, alan, tur in ((DOSYA, "kapilar", dict), (GRUP_DOSYA, "gruplar", list)):
        with _kilit:
            d, sorun = ayarlar.json_oku(yol)
        if not sorun and yol is DOSYA and d and not isinstance(d.get("kisiler", {}), dict):
            sorun = "içeriği beklenen biçimde değil"
        if not sorun and d and not isinstance(d.get(alan), tur):
            sorun = "içeriği beklenen biçimde değil"
        if sorun:
            L.append(f"{yol.as_posix()} okunamıyor: {sorun}")
    return L + takvim.sorunlar()


def degistirilebilir():
    """Birden çok dosyaya dokunan işlemlerden (kişi silme / adlandırma) önce: yarım kalmasın."""
    L = sorunlar()
    if L:
        raise ValueError(L[0] + ". Dosya düzeltilmeden değişiklik yapılamaz.")


def oku(degistirilecek=False):
    d = _dosya_oku(DOSYA, degistirilecek)
    if degistirilecek and not isinstance(d.get("kisiler", {}), dict):
        raise ValueError(f"{DOSYA.as_posix()} okunamıyor: içeriği beklenen biçimde değil. Dosya düzeltilmeden değişiklik yapılamaz.")
    k = d.get("kapilar") if isinstance(d.get("kapilar"), dict) else {}
    temiz = {}
    for kid, v in k.items():
        if isinstance(v, dict):
            temiz[str(kid)] = {"herkes": v.get("herkes") is True,
                               "istisna": [str(i) for i in v.get("istisna", []) if isinstance(i, str)]}
    return {"kapilar": temiz, "kisiler": _kurallar_temizle(d.get("kisiler"))}


def _kurallar_temizle(ham):
    """Kişiye özel kapı ayarları. Bozuk tek kayıt: yalnız o kişi o kapıya giremez."""
    import takvim
    sonuc = {}
    for isim, kapilar in (ham.items() if isinstance(ham, dict) else ()):
        for kid, k in (kapilar.items() if isinstance(kapilar, dict) else ()):
            tur = k.get("tur") if isinstance(k, dict) else None
            kayit = {"tur": tur if tur in ("hep", "yasak") else "yasak"}
            if tur == "saat":
                try:
                    kayit = {"tur": "saat", "hafta": takvim.hafta_dogrula(k.get("hafta"))}
                except ValueError:
                    pass
            if kayit["tur"] != "yasak" and k.get("tarih") is not None:
                try:
                    if tarih := takvim.tarih_dogrula(k["tarih"]):
                        kayit["tarih"] = tarih
                except ValueError:
                    kayit = {"tur": "yasak"}
            sonuc.setdefault(str(isim), {})[str(kid)] = kayit
    return sonuc


def _yaz(d):
    with _kilit:
        DOSYA.parent.mkdir(parents=True, exist_ok=True)
        gecici = DOSYA.with_suffix(".tmp")
        gecici.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
        gecici.replace(DOSYA)


def kapi_kurali(kapi_id, d=None):
    return (d or oku())["kapilar"].get(kapi_id) or _varsayilan(kapi_id)


def _dogrudan(isim, kapi_id, d=None):
    """Kapı kuralı (herkes/istisna) bu kişiye izin veriyor mu."""
    k = kapi_kurali(kapi_id, d)
    return k["herkes"] != (isim in k["istisna"])


def kisi_kurali(isim, kapi_id, d=None, saatler=None):
    """Kişinin bu kapı için KENDİ ayarı: {"tur": "hep" | "saat" | "yasak", ["hafta"]}; yoksa None (departmanına bakılır)."""
    d = d or oku()
    k = d["kisiler"].get(isim, {}).get(kapi_id)
    if k or not _dogrudan(isim, kapi_id, d):
        return k
    if saatler is None:
        import takvim
        saatler = takvim.oku()["kisiler"]
    return {"tur": "saat", "hafta": saatler[isim]} if isim in saatler else {"tur": "hep"}


def kisi_izinli(isim, kapi_id, d=None):
    """Bu kişinin bu kapıya kişiye özel yetkisi var mı (saatine bakılmaz)."""
    if not isim:
        return False
    k = kisi_kurali(isim, kapi_id, d)
    return bool(k) and k["tur"] != "yasak"


def izinliler(kapi_id, isimler, d=None):
    d = d or oku()
    return [i for i in isimler if kisi_izinli(i, kapi_id, d)]


def ayarla(kapi_id, isimler, izin):
    """Bir ya da birçok kişinin bu kapıdaki yetkisini ver (izin=True) / kaldır (izin=False)."""
    if not isinstance(izin, bool):
        raise ValueError("Geçersiz değer.")
    kisi_ayarla(isimler, {kapi_id: {"tur": "hep" if izin else "departman"}})      # o kapıdaki eski saat / yasak kalkar


def _kural_sil(d, isim, kapi_id):
    if d["kisiler"].get(isim, {}).pop(kapi_id, None) and not d["kisiler"][isim]:
        del d["kisiler"][isim]


def kisi_ayarla(isimler, kurallar):
    """Kişilerin kapı ayarları. kurallar: kapı id -> {"tur": "departman" | "hep" | "saat" | "yasak", "hafta", "tarih"}."""
    import takvim
    if not isinstance(kurallar, dict):
        raise ValueError("Geçersiz değer.")
    temiz = {}
    for kid, k in kurallar.items():
        tur = k.get("tur") if isinstance(k, dict) else None
        if tur not in ("departman", "hep", "saat", "yasak"):
            raise ValueError("Geçersiz kapı ayarı.")
        temiz[kid] = {"tur": tur, **({"hafta": takvim.hafta_dogrula(k.get("hafta"))} if tur == "saat" else {})}
        if tur in ("hep", "saat") and (tarih := takvim.tarih_dogrula(k.get("tarih"))):
            temiz[kid]["tarih"] = tarih
    d = oku(degistirilecek=True)
    for kid, k in temiz.items():
        for i in isimler:
            _kural_sil(d, i, kid)
            if k["tur"] != "departman":
                d["kisiler"].setdefault(i, {})[kid] = dict(k)
        _dogrudan_yaz(d, kid, isimler, k["tur"] in ("hep", "saat"))
    _yaz(d)


def _dogrudan_yaz(d, kapi_id, isimler, izin):
    k = d["kapilar"].setdefault(kapi_id, _varsayilan(kapi_id))
    istisna = set(k["istisna"])
    istisnada_olmali = izin != k["herkes"]       # herkes açıkken izin=False istisnadır; kapalıyken izin=True
    for i in isimler:
        if istisnada_olmali:
            istisna.add(i)
        else:
            istisna.discard(i)
    k["istisna"] = sorted(istisna, key=str.casefold)


def herkes_ayarla(kapi_id, herkes, isimler):
    """Kapının varsayılanı: yeni eklenen kişiler bu kapıya yetkili gelsin mi. Kayıtlı kişilerin (isimler) o anki
    yetkileri DEĞİŞMEZ: istisna listesi yeni varsayılana göre yeniden kurulur."""
    if not isinstance(herkes, bool):
        raise ValueError("Geçersiz değer.")
    d = oku(degistirilecek=True)
    simdiki = {i: _dogrudan(i, kapi_id, d) for i in isimler}
    d["kapilar"][kapi_id] = {"herkes": herkes,
                             "istisna": sorted((i for i, iz in simdiki.items() if iz != herkes), key=str.casefold)}
    _yaz(d)


def kisi_adlandir(eski, yeni):
    d = oku(degistirilecek=True)
    degisti = False
    for k in d["kapilar"].values():
        if eski in k["istisna"]:
            k["istisna"] = sorted({yeni if i == eski else i for i in k["istisna"]}, key=str.casefold)
            degisti = True
    if eski in d["kisiler"]:
        d["kisiler"][yeni] = d["kisiler"].pop(eski)
        degisti = True
    if degisti:
        _yaz(d)


def kisi_sil(isim):
    d = oku(degistirilecek=True)
    degisti = d["kisiler"].pop(isim, None) is not None
    for k in d["kapilar"].values():
        if isim in k["istisna"]:
            k["istisna"].remove(isim)
            degisti = True
    if degisti:
        _yaz(d)


def kapi_sil(kapi_id):
    """Silinen kapının kuralları da gider: aynı kapı yeniden eklenirse kimsenin yetkisi olmadan başlar."""
    d = oku(degistirilecek=True)
    vardi = d["kapilar"].pop(kapi_id, None) is not None
    for i in [i for i, k in d["kisiler"].items() if kapi_id in k]:
        _kural_sil(d, i, kapi_id)
        vardi = True
    if vardi:
        _yaz(d)


# ------------------------------------------------------------------ departmanlar (eski adı: erişim grupları)
# data/gruplar.json: {"gruplar": [{"id": "g1", "ad": "Ofis", "kapilar": ["ana_kapi", "d81b2c4e0"],
#                                  "saat": null | 7 günlük aralık listesi (takvim.py biçimi), "uyeler": ["Ad Soyad", ...],
#                                  "saatler": {"ana_kapi": null | 7 gün, ...}}]}   <- kapı bazlı saat; kaydı olmayan kapıda "saat"
# Arayüzdeki adı "Departman". Kişinin o kapı için kendi ayarı yoksa departmanı belirler: kişi, kapıyı içeren
# bir departmanın üyesi VE departmanın saati uygunsa girer (saat None = sistem çalışırken her zaman).
GRUP_DOSYA = Path("data/gruplar.json")
EN_COK_GRUP = 50


def gruplar_oku(degistirilecek=False):
    d = _dosya_oku(GRUP_DOSYA, degistirilecek)
    temiz = []
    for g in d.get("gruplar", []) if isinstance(d.get("gruplar"), list) else []:
        if isinstance(g, dict) and isinstance(g.get("id"), str) and isinstance(g.get("ad"), str):
            temiz.append({"id": g["id"], "ad": g["ad"],
                          "kapilar": [str(k) for k in g.get("kapilar", []) if isinstance(k, str)],
                          "saat": g.get("saat") if isinstance(g.get("saat"), list) else None,
                          "saatler": _saatler_temizle(g.get("saatler")),
                          "uyeler": [str(i) for i in g.get("uyeler", []) if isinstance(i, str)]})
    return temiz


def _saatler_temizle(ham):
    """Bozuk saat kaydı: departman o kapıyı hiçbir gün açmaz."""
    import takvim
    sonuc = {}
    for kid, h in (ham.items() if isinstance(ham, dict) else ()):
        try:
            sonuc[str(kid)] = None if h is None else takvim.hafta_dogrula(h)
        except ValueError:
            sonuc[str(kid)] = [[] for _ in takvim.GUNLER]
    return sonuc


def grup_saati(g, kapi_id):
    """Departmanın bu kapıdaki saatleri; None = sistem çalışırken her zaman."""
    return g["saatler"][kapi_id] if kapi_id in g["saatler"] else g["saat"]


def _gruplar_yaz(gruplar):
    with _kilit:
        GRUP_DOSYA.parent.mkdir(parents=True, exist_ok=True)
        gecici = GRUP_DOSYA.with_suffix(".tmp")
        gecici.write_text(json.dumps({"gruplar": gruplar}, ensure_ascii=False, indent=1), encoding="utf-8")
        gecici.replace(GRUP_DOSYA)


def _grup_alanlari(g, v, kapi_idleri, isimler, gruplar):
    import takvim
    if "ad" in v:
        ad = " ".join(str(v["ad"] or "").split())
        if not 1 <= len(ad) <= 40:
            raise ValueError("Departman adı 1–40 karakter olmalı.")
        if any(x["ad"].casefold() == ad.casefold() and x["id"] != g.get("id") for x in gruplar):
            raise ValueError(f"“{ad}” adında bir departman zaten var.")
        g["ad"] = ad
    if "kapilar" in v:
        k = v["kapilar"]
        if not isinstance(k, list) or any(x not in kapi_idleri for x in k):
            raise ValueError("Kapı bulunamadı.")
        g["kapilar"] = [x for x in kapi_idleri if x in k]          # kapı sırasıyla, tekrarsız
    if "saat" in v:
        g["saat"] = None if v["saat"] is None else takvim.hafta_dogrula(v["saat"])
    if "saatler" in v:
        if not isinstance(v["saatler"], dict) or any(x not in g["kapilar"] for x in v["saatler"]):
            raise ValueError("Kapı bulunamadı.")
        g["saatler"] = {x: None if h is None else takvim.hafta_dogrula(h) for x, h in v["saatler"].items()}
    g["saatler"] = {x: h for x, h in g["saatler"].items() if x in g["kapilar"]}
    if "uyeler" in v:
        u = v["uyeler"]
        if not isinstance(u, list) or any(i not in isimler for i in u):
            raise ValueError("Kişi bulunamadı.")
        g["uyeler"] = sorted(set(u), key=str.casefold)


def grup_ekle(v, kapi_idleri, isimler):
    gruplar = gruplar_oku(degistirilecek=True)
    if len(gruplar) >= EN_COK_GRUP:
        raise ValueError(f"En fazla {EN_COK_GRUP} departman olabilir.")
    no = 1 + max([int(g["id"][1:]) for g in gruplar if g["id"][1:].isdigit()] or [0])
    g = {"id": f"g{no}", "ad": "", "kapilar": [], "saat": None, "saatler": {}, "uyeler": []}
    _grup_alanlari(g, {"ad": v.get("ad"), **{a: v[a] for a in ("kapilar", "saat", "saatler", "uyeler") if a in v}}, kapi_idleri, isimler, gruplar)
    gruplar.append(g)
    _gruplar_yaz(gruplar)
    return g


def grup_guncelle(v, kapi_idleri, isimler):
    gruplar = gruplar_oku(degistirilecek=True)
    g = next((g for g in gruplar if g["id"] == v.get("id")), None)
    if g is None:
        raise ValueError("Departman bulunamadı.")
    _grup_alanlari(g, {a: v[a] for a in ("ad", "kapilar", "saat", "saatler", "uyeler") if a in v}, kapi_idleri, isimler, gruplar)
    _gruplar_yaz(gruplar)
    return g


def grup_uye(gid, isim, uye, isimler):
    if not isinstance(uye, bool) or isim not in isimler:
        raise ValueError("Geçersiz değer.")
    gruplar = gruplar_oku(degistirilecek=True)
    g = next((g for g in gruplar if g["id"] == gid), None)
    if g is None:
        raise ValueError("Departman bulunamadı.")
    s = set(g["uyeler"])
    (s.add if uye else s.discard)(isim)
    g["uyeler"] = sorted(s, key=str.casefold)
    _gruplar_yaz(gruplar)
    return g


def grup_uyelikleri(isimler, ekle, cikar, uygula=True):
    """Kişileri birden çok departmana ekle / çıkar (kişi penceresi). uygula=False: yalnız doğrula."""
    gruplar = gruplar_oku(degistirilecek=True)
    if not all(isinstance(L, list) and all(any(g["id"] == x for g in gruplar) for x in L) for L in (ekle, cikar)):
        raise ValueError("Departman bulunamadı.")
    if not uygula or not (ekle or cikar):
        return
    for g in gruplar:
        s = set(g["uyeler"])
        if g["id"] in ekle:
            s |= set(isimler)
        elif g["id"] in cikar:
            s -= set(isimler)
        g["uyeler"] = sorted(s, key=str.casefold)
    _gruplar_yaz(gruplar)


def grup_sil(gid):
    gruplar = gruplar_oku(degistirilecek=True)
    kalan = [g for g in gruplar if g["id"] != gid]
    if len(kalan) == len(gruplar):
        raise ValueError("Departman bulunamadı.")
    _gruplar_yaz(kalan)


def _grup_isim_esitle(fn):
    gruplar = gruplar_oku(degistirilecek=True)
    degisti = False
    for g in gruplar:
        yeni = fn(g["uyeler"])
        if yeni != g["uyeler"]:
            g["uyeler"], degisti = yeni, True
    if degisti:
        _gruplar_yaz(gruplar)


def grup_kisi_adlandir(eski, yeni):
    _grup_isim_esitle(lambda u: sorted({yeni if i == eski else i for i in u}, key=str.casefold))


def grup_kisi_sil(isim):
    _grup_isim_esitle(lambda u: [i for i in u if i != isim])


def grup_kapi_sil(kapi_id):
    gruplar = gruplar_oku(degistirilecek=True)
    if any(kapi_id in g["kapilar"] for g in gruplar):
        for g in gruplar:
            g["kapilar"] = [k for k in g["kapilar"] if k != kapi_id]
            g["saatler"].pop(kapi_id, None)
        _gruplar_yaz(gruplar)


def karar(isim, kapi_id, simdi=None):
    """Otomatik açma için yetki + saat kararı. Döner (izinli, durum, neden); durum: None | "yetkisiz" | "izin_disi" | "ayar_hatasi"."""
    import takvim
    from datetime import datetime
    simdi = simdi or datetime.now()
    if not isim:
        return False, "yetkisiz", "kişi tanınmadı"
    bozuk = sorunlar()
    if bozuk:                                    # kimin yetkili olduğu bilinmiyor: kapı kapalı kalır
        return False, "ayar_hatasi", "; ".join(bozuk)
    k = kisi_kurali(isim, kapi_id)
    if k:                                        # kişinin kendi ayarı: departmana bakılmaz
        if k["tur"] == "yasak":
            return False, "yetkisiz", f"{isim} için bu kapı kapatılmış (kişiye özel)"
        if not takvim.tarih_uygun(k.get("tarih"), simdi):
            return False, "izin_disi", f"{isim}: kişiye özel tarihleri dışında"
        if k["tur"] == "hep" or takvim._ici(k["hafta"], simdi):
            return True, None, "kişiye özel yetki"
        return False, "izin_disi", f"{isim}: kişiye özel saatleri dışında"
    gruplar = [g for g in gruplar_oku() if isim in g["uyeler"] and kapi_id in g["kapilar"]]
    for g in gruplar:
        saat = grup_saati(g, kapi_id)
        if saat is None or takvim._ici(saat, simdi):
            return True, None, f"departman: {g['ad']}"
    if gruplar:
        return False, "izin_disi", f"{isim}: {', '.join(g['ad'] + ' departmanının saatleri' for g in gruplar)} dışında"
    return False, "yetkisiz", f"{isim} için bu kapıya yetki yok (kişiye özel ya da departman)"
