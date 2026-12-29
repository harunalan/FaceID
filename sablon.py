"""Kişi başına yüz şablonu havuzu: zamanla değişen yüze (ışık, kıyafet, sakal, mevsim) kademeli uyum.

Her kişi için:
  çapa      : en fazla SABLON_CAPA örnek. Kullanıcının onayladığı (arşiv işaretleri + canlıda onaylanan) geçişlerden,
              birbirinden farklı olanlar seçilir. Otomatik ASLA silinmez. Sistemin "temel yüzü".
  güncel    : en fazla SABLON_GUNCEL örnek. Kesin tanınan canlı geçişler (ve çapaya sığmayan onaylılar).
  karantina : kesin tanınan yeni geçiş önce burada SABLON_KARANTINA_SAAT bekler; bu sürede "yanlış/kayıtsız"
              işaretlenirse hiç kullanılmadan düşer. Süre dolunca güncel havuza (yer varsa) ya da aday kuyruğuna geçer.
  aday      : güncel havuz doluyken bekleyen yeni örnekler (en yeni SABLON_ADAY_MAX tutulur).
  arsiv     : aday kuyruğundan taşan eski örnekler. Tanımada kullanılmaz ama imzası SİLİNMEZ (kullanıcı:
              kayıtlı kişinin yüz imzası kendiliğinden asla silinmez; yalnız yönetici kişiyi silince ya da işareti düzeltince).

Yabancı yüz ayıklama: takip, arka arkaya yürüyen iki kişinin yüzünü aynı geçişe karıştırabilir. Kullanıcının
onayladığı geçişten uyumsuz yüzler ayıklanır (temiz). Kendiliğinden öğrenilecek geçişte TEK uyumsuz yüz bile varsa o geçiş hiç
alınmaz: iki kişi yarı yarıya karışınca hangisinin doğru olduğu bilinemez. Boşalan güncel yerler temiz adaylardan dolar.

Aylık kademeli yenileme: her kişinin ayın sabit bir günü var (kişiler farklı günlere dağılır). O gün güncel havuzun
SABLON_YENILEME_ADET örneği (en eski ve en çok benzeri olanlar) adaylardan en farklı olanlarla değişir. Hepsi aynı anda
değişmez: her örnek ~4 ay yaşar. Değişimden sonra kişinin son 14 günlük geçişleri yeni galeriyle yeniden ölçülür;
tanıma kötüleşirse değişim geri alınır. Aday yoksa (izin/tatil) hiçbir şey silinmez.

Tanıma galerisi = çapa + güncel. Bunların dışındaki canlı yüz imzaları 30 gün sonra silinir (canli.py temizliği).
Kayıtlar: data/sablon/havuz.json (+ her yenilemeden önce havuz_onceki.json). Kapı eşiğine dokunmaz.
"""
import hashlib
import json
import threading
import time
from datetime import datetime
from pathlib import Path

import numpy as np

import ayarlar

KLASOR = Path("data/sablon")
HAVUZ = KLASOR / "havuz.json"
# Giriş kaydı 30 günde silinir (saklama.py). Havuzdaki canlı örneğin şablon için gereken en az bilgisi buraya taşınır
# (fotoğraf yok); örnek havuzdan çıkınca ya da kişi silinince buradan ve imzası diskten silinir.
ORNEKLER = KLASOR / "ornekler.json"
ORNEK_ALANLARI = ("id", "t", "yon", "isim", "gercek", "kontrol", "skor", "ikinci_skor", "yuz_sayisi")
ONCEKI = KLASOR / "havuz_onceki.json"
IMZA = Path("data/canli/imza")

CAPA = ayarlar.tamsayi("SABLON_CAPA")
GUNCEL = ayarlar.tamsayi("SABLON_GUNCEL")
YENILEME_ADET = ayarlar.tamsayi("SABLON_YENILEME_ADET")
MIN_GUVEN = ayarlar.tamsayi("SABLON_MIN_GUVEN")
KARANTINA_SAAT = ayarlar.tamsayi("SABLON_KARANTINA_SAAT")
ADAY_MAX = 60
GUNCEL_ALT = 10            # güncel havuz bundan aşağı inmez
MIN_YUZ = 4                # otomatik aday için en az yüz
MIN_FARK = 0.08            # en iyi ile ikinci en yakın kişi arasındaki en az fark
SAGLIK_TOLERANS = 0.02     # yenileme sonrası ortalama benzerlik bundan fazla düşerse geri al
if not (1 <= CAPA <= 200 and 1 <= GUNCEL <= 400 and 1 <= YENILEME_ADET <= GUNCEL and 90 <= MIN_GUVEN <= 99):
    raise ValueError(".env: SABLON_* değerleri geçersiz")

_kilit = threading.RLock()


# ------------------------------------------------------------------ yardımcılar
def _yaz(yol, d):
    yol.parent.mkdir(parents=True, exist_ok=True)
    t = yol.with_suffix(".tmp")
    t.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
    t.replace(yol)


def _kati_oku(yol, yoksa):
    """Dosya yoksa 'yoksa'; var ama okunamıyorsa HATA verir (boş sayılırsa kayıtlı kişilerin imzaları silinirdi)."""
    try:
        d = json.loads(yol.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return yoksa
    if not isinstance(d, dict):
        raise ValueError(f"{yol} bozuk")
    return d


def sakli_oku():
    """{olay id: en az bilgi} : giriş kaydı silinmiş ama şablonda kullanılan canlı örnekler."""
    with _kilit:
        return _kati_oku(ORNEKLER, {})


def kayitli_kisiler():
    """Kayıtlı kişi adları; dosya okunamıyorsa hata (kimse kayıtlı değil sanılıp imzalar silinmesin)."""
    import birlestir
    return {k["isim"] for k in _kati_oku(birlestir.KISILER, {"kisiler": []})["kisiler"]}


def sakli_yaz(d):
    with _kilit:
        _yaz(ORNEKLER, d)


def _oku():
    return _kati_oku(HAVUZ, {"surum": 1, "kisiler": {}, "tarihce": []})


def _skor(a, b):
    S = a @ b.T
    k = max(1, min(S.size // 4, 6))
    return float(np.sort(S.ravel())[-k:].mean())


def _ort(E):
    v = E.mean(0)
    return v / (np.linalg.norm(v) + 1e-9)


def temiz(E):
    """Geçişin ana yüzüne (diğerlerine en çok benzeyen: medoid) benzemeyen yüzleri çıkarır. Arşiv hattındaki kuralla
    aynı (birlestir.gecis_isle, ESIKLER["temiz"])."""
    import birlestir
    if len(E) < 3:
        return E
    medoid = E[int(np.argmax((E @ E.T).sum(1)))]
    return E[E @ medoid >= birlestir.ESIKLER["temiz"]]


def kisi_gunu(isim):
    """Kişinin aylık yenileme günü (1-28), isimden sabit türetilir: kişiler aya dağılır."""
    return int(hashlib.sha1(isim.encode("utf-8")).hexdigest(), 16) % 28 + 1


def _farkli_sec(adaylar, n, mevcut=()):
    """En uzak nokta seçimi: mevcut örneklere ve birbirine en az benzeyenleri seçer (çeşitlilik)."""
    secilen, kalan = [], list(adaylar)
    mer = [m for m in mevcut]
    while kalan and len(secilen) < n:
        if not mer:
            merkez = _ort(np.stack([v for _, v in kalan]))
            i = int(np.argmax([float(v @ merkez) for _, v in kalan]))      # ilk: en tipik örnek
        else:
            i = int(np.argmin([max(float(v @ m) for m in mer) for _, v in kalan]))
        r, v = kalan.pop(i)
        secilen.append(r)
        mer.append(v)
    return secilen


# ------------------------------------------------------------------ veri kaynakları
def _kaynaklar(onb, etiket, olaylar, kisiler, arsiv=()):
    """Döner: (E: ref->imza matrisi, onayli: kişi->[(ref, t)], kesin: kişi->[(ref, t)])
    arsiv: imzası diskte duran ama tanımada kullanılmayan canlı ref'ler; okunmaz, E'de None olur."""
    import canli                                    # döngüsel içe aktarmayı önle
    E, onayli, kesin = {}, {}, {}
    ids = {o["id"] for o in olaylar}
    olaylar = list(olaylar) + [r for i, r in sakli_oku().items() if i not in ids]   # kaydı silinmiş şablon örnekleri
    if onb:
        for g in onb[1]:
            ad = etiket.get(g["anahtar"])
            if ad in kisiler:
                r = "a:" + g["anahtar"]
                E[r] = g["E"]
                onayli.setdefault(ad, []).append((r, g["ilk_t"]))
    for o in olaylar:
        f = IMZA / f"{o['id']}.npy"
        if o.get("yon") != "geliyor" or not f.exists():
            continue
        ad_onay = o.get("gercek") or (o.get("isim") if o.get("kontrol") == "dogru" else None)
        r = "c:" + o["id"]
        if o.get("kontrol") and ad_onay in kisiler:
            E[r] = None if r in arsiv else temiz(np.load(f))
            onayli.setdefault(ad_onay, []).append((r, o["t"]))
        elif (not o.get("kontrol") and o.get("isim") in kisiler and canli.guven(o.get("skor")) >= MIN_GUVEN
              and o.get("yuz_sayisi", 0) >= MIN_YUZ
              and (o.get("ikinci_skor") is None or o["skor"] - o["ikinci_skor"] >= MIN_FARK)):
            e = None if r in arsiv else np.load(f)
            if e is not None and len(temiz(e)) < len(e):               # içinde başkasının yüzü olabilir: kendiliğinden öğrenme
                continue
            E[r] = e
            kesin.setdefault(o["isim"], []).append((r, o["t"]))
    return E, onayli, kesin


# ------------------------------------------------------------------ uzlaştırma + galeri
def galeri(onb, etiket, olaylar, kisiler):
    """Havuzu güncel verilerle uzlaştırır ve tanıma galerisini döner: [(isim, imza matrisi), ...].
    canli._galeri_tazele her 30 sn çağırır. İlk çalışmada havuzu mevcut verilerden kurar."""
    with _kilit:
        d = _oku()
        E, onayli, kesin = _kaynaklar(onb, etiket, olaylar, kisiler, _arsiv_ref(d))
        simdi = time.time()
        degisti = False
        for ad in list(d["kisiler"]):                  # silinen kişi: havuzu da gider
            if ad not in kisiler:
                del d["kisiler"][ad]
                degisti = True
        for ad in sorted(kisiler):
            h = d["kisiler"].get(ad)
            ony = {r: t for r, t in onayli.get(ad, [])}
            kes = {r: t for r, t in kesin.get(ad, [])}
            gecerli = lambda r: r in E and (r in ony or r in kes)          # noqa: E731
            if h is None:                                                  # ilk kurulum
                h = {"gun": kisi_gunu(ad), "son_tur": None, "capa": [], "guncel": [], "aday": [], "karantina": []}
                d["kisiler"][ad] = h
                degisti = True
            # 1) artık geçersiz olanları çıkar (işaret değişti, kişi değişti, imza silindi)
            once = len(h["capa"])
            h["capa"] = [r for r in h["capa"] if r in E and r in ony]           # çapa: yalnızca onaylılar
            degisti |= len(h["capa"]) != once
            h.setdefault("arsiv", [])
            for alan in ("guncel", "aday", "karantina", "arsiv"):
                once = len(h[alan])
                h[alan] = [x for x in h[alan] if gecerli(x["ref"])]
                degisti |= len(h[alan]) != once
            var = set(h["capa"]) | {x["ref"] for a in ("guncel", "aday", "karantina", "arsiv") for x in h[a]}
            # 2) yeni onaylılar: önce çapaya (çeşitlilikle), sığmayan güncel/aday'a
            yeni_ony = [(r, E[r]) for r in ony if r not in var]
            if yeni_ony:
                yer = CAPA - len(h["capa"])
                cap_sec = _farkli_sec([(r, _ort(v)) for r, v in yeni_ony], yer, [_ort(E[r]) for r in h["capa"]]) if yer > 0 else []
                h["capa"] += cap_sec
                for r, _ in yeni_ony:
                    if r in cap_sec:
                        continue
                    hedef = "guncel" if len(h["guncel"]) < GUNCEL else "aday"
                    h[hedef].append({"ref": r, "t": ony[r], "eklenme": simdi})
                degisti = True
            # 3) yeni kesin tanınanlar: karantinaya (ilk kurulumda geçmiş olanlar doğrudan aday sayılır)
            for r, t in kes.items():
                if r in var:
                    continue
                h["karantina"].append({"ref": r, "t": t, "eklenme": simdi})
                degisti = True
            # 4) karantinası dolanlar: çapaya benziyorsa güncel/aday'a geç, değilse düş
            capa_E = [E[r] for r in h["capa"]]
            kalan = []
            for x in h["karantina"]:
                if simdi - x["t"] < KARANTINA_SAAT * 3600:      # süre geçişin olduğu andan sayılır
                    kalan.append(x)
                    continue
                import birlestir
                if capa_E and max(_skor(E[x["ref"]], c) for c in capa_E) < birlestir.ESIKLER["tanima"]:
                    degisti = True                   # çapaya benzemiyor: kaymayı önlemek için alınmaz
                    continue
                hedef = "guncel" if len(h["guncel"]) < GUNCEL else "aday"
                h[hedef].append({"ref": x["ref"], "t": x["t"], "eklenme": simdi})
                degisti = True
            h["karantina"] = kalan
            # 4b) güncelde yer açıldıysa bekleyen adaylardan doldur (çapaya benzeyen, birbirinden en farklı olanlar)
            yer = GUNCEL - len(h["guncel"])
            if yer > 0 and h["aday"] and capa_E:
                import birlestir
                uygun = [(x["ref"], _ort(E[x["ref"]])) for x in h["aday"]
                         if max(_skor(E[x["ref"]], c) for c in capa_E) >= birlestir.ESIKLER["tanima"]]
                sec = set(_farkli_sec(uygun, yer, [_ort(E[r]) for r in h["capa"]] + [_ort(E[x["ref"]]) for x in h["guncel"]]))
                if sec:
                    h["guncel"] += [x for x in h["aday"] if x["ref"] in sec]
                    h["aday"] = [x for x in h["aday"] if x["ref"] not in sec]
                    degisti = True
            # 5) aday kuyruğu sınırı: en yeniler kalır, taşan arşive geçer (imzası silinmez)
            if len(h["aday"]) > ADAY_MAX:
                sirali = sorted(h["aday"], key=lambda x: -x["t"])
                h["aday"] = sirali[:ADAY_MAX]
                h["arsiv"] += sirali[ADAY_MAX:]
                degisti = True
        if degisti:
            _yaz(HAVUZ, d)
        sonuc = []
        for ad, h in d["kisiler"].items():
            for r in h["capa"] + [x["ref"] for x in h["guncel"]]:
                if r in E:
                    sonuc.append((ad, E[r]))
        return sonuc


def _arsiv_ref(d):
    return {x["ref"] for h in d["kisiler"].values() for x in h.get("arsiv", [])}


def korunan(olaylar=()):
    """Temizlikte silinmeyecek canlı geçiş kimlikleri: havuzlardaki tüm canlı örnekler + yöneticinin kayıtlı bir kişiye
    işaretlediği geçişler (havuza henüz girmemiş olabilir). Havuz ya da kişi listesi okunamıyorsa hata: hiçbir şey silinmez."""
    with _kilit:
        if not HAVUZ.exists():
            raise FileNotFoundError(HAVUZ)
        d = _oku()
        kayitli = kayitli_kisiler()
        k = set()
        for h in d["kisiler"].values():
            for r in h["capa"] + [x["ref"] for a in ("guncel", "aday", "karantina", "arsiv") for x in h.get(a, [])]:
                if r.startswith("c:"):
                    k.add(r[2:])
        for o in list(olaylar) + list(sakli_oku().values()):
            if o.get("kontrol") and (o.get("gercek") or (o.get("isim") if o["kontrol"] == "dogru" else None)) in kayitli:
                k.add(o["id"])
        return k


def adlandir(eski, yeni):
    """Kişinin adı değişti: havuzu ve saklı örnekleri yeni ada taşınır (yoksa imzaları sahipsiz kalıp silinirdi)."""
    with _kilit:
        d = _oku()
        if eski in d["kisiler"]:
            d["kisiler"][yeni] = d["kisiler"].pop(eski)
            _yaz(HAVUZ, d)
        s = sakli_oku()
        degisen = [(o, a) for o in s.values() for a in ("isim", "gercek") if o.get(a) == eski]
        for o, a in degisen:
            o[a] = yeni
        if degisen:
            sakli_yaz(s)


def ozet(isim):
    try:
        d = _oku()
    except (OSError, ValueError):
        return None
    h = d["kisiler"].get(isim)
    if not h:
        return None
    bugun = datetime.now()
    gun = h["gun"]
    ay = bugun.month + (1 if bugun.day > gun or h.get("son_tur") == f"{bugun:%Y-%m}" else 0)
    yil = bugun.year + (1 if ay > 12 else 0)
    return {"capa": len(h["capa"]), "guncel": len(h["guncel"]), "aday": len(h["aday"]),
            "karantina": len(h["karantina"]), "son_tur": h.get("son_tur"),
            "sonraki": f"{yil}-{(ay - 1) % 12 + 1:02d}-{gun:02d}"}


# ------------------------------------------------------------------ aylık kademeli yenileme
def aylik_bakim(onb, etiket, olaylar, kisiler, simdi=None, zorla_kisi=None):
    """Saatte bir çağrılır. Bugün sırası gelen kişide güncel havuzun YENILEME_ADET örneğini yeniler."""
    simdi_dt = simdi or datetime.now()
    ay = f"{simdi_dt:%Y-%m}"
    with _kilit:
        d = _oku()
        E, _, _ = _kaynaklar(onb, etiket, olaylar, kisiler, _arsiv_ref(d))
        rapor = []
        for ad, h in d["kisiler"].items():
            if zorla_kisi != ad and (simdi_dt.day != h["gun"] or h.get("son_tur") == ay):
                continue
            adaylar = [x for x in h["aday"] if x["ref"] in E]
            h["son_tur"] = ay
            if not adaylar or len(h["guncel"]) < GUNCEL_ALT:
                rapor.append(f"{ad}: yenileme atlandı (aday {len(adaylar)}, güncel {len(h['guncel'])})")
                continue
            n = min(YENILEME_ADET, len(adaylar))                # değişen kadar girer: güncel havuz küçülmez
            guncel = [x for x in h["guncel"] if x["ref"] in E]
            # çıkacaklar: en eski yarıdan, galeride en çok benzeri olanlar (bilgi kaybı en az)
            havuz_E = [_ort(E[r]) for r in h["capa"]] + [_ort(E[x["ref"]]) for x in guncel]
            eski = sorted(guncel, key=lambda x: x["t"])[:max(n, len(guncel) // 2)]

            def benzerlik(x):
                v = _ort(E[x["ref"]])
                return sorted((float(v @ m) for m in havuz_E), reverse=True)[1]   # kendisi hariç en yakın
            cikan = sorted(eski, key=benzerlik, reverse=True)[:n]
            kalan = [x for x in guncel if x not in cikan]
            # girecekler: adaylardan, kalan galeriye en az benzeyenler (çeşitlilik)
            secilen = _farkli_sec([(x["ref"], _ort(E[x["ref"]])) for x in adaylar], len(cikan),
                                  [_ort(E[r]) for r in h["capa"]] + [_ort(E[x["ref"]]) for x in kalan])
            yeni = kalan + [x for x in adaylar if x["ref"] in secilen]
            # sağlık kontrolü: kişinin son 14 günlük geçişleri eski ve yeni galeriyle
            test = [r for r, x in E.items() if x is not None and r.startswith("c:") and r not in {y["ref"] for y in yeni} | set(h["capa"])
                    and _olay_t(olaylar, r) >= simdi_dt.timestamp() - 14 * 86400 and _olay_kisi(olaylar, r) == ad]
            eski_gal = [E[r] for r in h["capa"]] + [E[x["ref"]] for x in guncel]
            yeni_gal = [E[r] for r in h["capa"]] + [E[x["ref"]] for x in yeni]
            if test:
                o_eski = float(np.mean([max(_skor(E[r], G) for G in eski_gal) for r in test]))
                o_yeni = float(np.mean([max(_skor(E[r], G) for G in yeni_gal) for r in test]))
            else:
                o_eski = o_yeni = None
            if o_eski is not None and o_yeni < o_eski - SAGLIK_TOLERANS:
                rapor.append(f"{ad}: yenileme GERİ ALINDI (benzerlik {o_eski:.3f} -> {o_yeni:.3f})")
                continue
            _yaz(ONCEKI, json.loads(json.dumps(d)))   # bir önceki sürüm
            h["guncel"] = yeni
            h["aday"] = [x for x in h["aday"] if x["ref"] not in secilen]
            rapor.append(f"{ad}: {len(cikan)} örnek yenilendi" +
                         (f" (son 14 gün benzerlik {o_eski:.3f} -> {o_yeni:.3f})" if o_eski is not None else ""))
        if rapor:
            d["tarihce"] = (d.get("tarihce", []) + [{"zaman": simdi_dt.isoformat(timespec="seconds"), "rapor": rapor}])[-200:]
            _yaz(HAVUZ, d)
        return rapor


def _olay_t(olaylar, r):
    o = next((o for o in olaylar if o["id"] == r[2:]), None)
    return o["t"] if o else 0


def _olay_kisi(olaylar, r):
    o = next((o for o in olaylar if o["id"] == r[2:]), None)
    if not o:
        return None
    return o.get("gercek") or o.get("isim")
