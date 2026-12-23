"""Geçiş bazlı net yüz + kullanıcı etiketleri + günler arası eşleştirme + tanıma.

Arşiv günleri (data/tani/<gün>) her geçiş (iz) için hizalı 224x224 yüz karelerini içerir.
Bu adım tüm günlerin geçişlerini birlikte ele alır:
  hazirla  (ağır, önbellekli): her geçişin karelerinden imza çıkarır (AuraFace), geçişe karışmış başka
           kişinin karelerini atar, kalanları optik akışla piksel düzeyinde hizalayıp tek net yüz yapar.
  duzenle  (hafif): kullanıcı etiketlerini (kişi / kullanılmayacak) uygular, etiketsiz geçişleri
           benzerliğe göre gruplar, her geçiş için "bu kim olabilir" önerisi ve kayıtlı kişi tanıması yapar.
Çıktı: data/tani/gecisler.json (etiketleme ekranı)

Etiketler: data/kayitli/kisiler.json (isim listesi), data/kayitli/etiketler.json ({geçiş: isim | KULLANILMAYACAK})

    python birlestir.py
"""
import json
from datetime import datetime
from pathlib import Path

import cv2
import numpy as np

import onarim

KOK = Path("data/tani")
KISILER = Path("data/kayitli/kisiler.json")
ETIKETLER = Path("data/kayitli/etiketler.json")
KULLANILMAYACAK = "__kullanilmayacak__"

# Yüz imzası modeli: AuraFace-v1 (Apache-2.0, ticari kullanıma uygun; huggingface.co/fal/AuraFace-v1).
AURAFACE = Path("models/auraface_glintr100.onnx")
MODEL = "auraface"      # önbellekteki geçişlerin hangi modelle hazırlandığını belirtir
ESIKLER = {"temiz": 0.28, "eslesme": 0.45, "olasi": 0.38, "tanima": 0.43}   # ölçüm: aynı kişi ~0.48-0.53, farklı <= ~0.40

MIN_KARE = 2            # karşılaştırmaya girmek için gereken temiz kare
MIN_GEN = 26            # bu kadar kare en az bu genişlikte (px); daha küçük yüzler tanımaya yetmiyor
AKIS_ESIK = 0.80        # hizalama sonrası korelasyon; altındaki kare birleştirmeye girmez
B = 224
SURUM = 2               # imza/temizlik değişince artır: önbellek tamamen yenilenir
GORSEL = 4              # sadece görüntü iyileştirme değişince artır: imzalar korunur, resim yenilenir
GOSTER_GEN = 40         # işaretsiz geçiş gösterilmesi için en iyi karede en az bu yüz genişliği (px)
GOSTER_KALITE = 0.25    # ... ve en az bu yüz kalitesi. Ölçüm: kişi işaretlilerin %96'sı
                        # bu sınırın üstünde, kullanılmayacak işaretlilerin %82'si altında.

_net = None


def imza(img224):
    """Hizalı yüzden birim uzunlukta imza (ayna görüntüsüyle ortalanmış)."""
    global _net
    if _net is None:
        _net = cv2.dnn.readNetFromONNX(str(AURAFACE))
    toplam = 0
    for im in (img224, cv2.flip(img224, 1)):
        x = cv2.resize(im, (112, 112), interpolation=cv2.INTER_AREA)
        _net.setInput(cv2.dnn.blobFromImage(x, 1 / 127.5, (112, 112), (127.5, 127.5, 127.5), swapRB=True))
        f = _net.forward().flatten()
        toplam = toplam + f / (np.linalg.norm(f) + 1e-9)
    return toplam / (np.linalg.norm(toplam) + 1e-9)


def _maske():
    m = np.zeros((B, B), np.uint8)
    cv2.ellipse(m, (B // 2, int(B * 0.56)), (int(B * 0.33), int(B * 0.42)), 0, 0, 360, 255, -1)
    return m


MASKE = _maske()


def netlik(img):
    g = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    return float(cv2.Laplacian(g, cv2.CV_64F)[MASKE > 0].var())


# ------------------------------------------------------------------ aynı geçişin karelerini birleştirme
def _renk_esle(img, ref):
    """Kareyi referansın ışık/renk dağılımına getirir (yüz bölgesinde LAB ortalama/sapma)."""
    a = cv2.cvtColor(img, cv2.COLOR_BGR2LAB).astype(np.float32)
    r = cv2.cvtColor(ref, cv2.COLOR_BGR2LAB).astype(np.float32)
    m = MASKE > 0
    for c in range(3):
        am, asd = a[..., c][m].mean(), a[..., c][m].std() + 1e-3
        rm, rsd = r[..., c][m].mean(), r[..., c][m].std() + 1e-3
        a[..., c] = (a[..., c] - am) * (rsd / asd) + rm
    return cv2.cvtColor(np.clip(a, 0, 255).astype(np.uint8), cv2.COLOR_LAB2BGR)


def _gri(img):
    return cv2.GaussianBlur(cv2.cvtColor(img, cv2.COLOR_BGR2GRAY), (0, 0), 1.5)


def _ncc(a, b):
    m = MASKE > 0
    x, y = a[m].astype(np.float32), b[m].astype(np.float32)
    x, y = x - x.mean(), y - y.mean()
    return float((x * y).sum() / (np.sqrt((x * x).sum() * (y * y).sum()) + 1e-9))


def kareleri_birlestir(kareler):
    """En net önden kareyi referans alır; diğerlerini ışığa göre eşleyip optik akışla
    piksel piksel referansa oturtur, iyi oturanları ağırlıklı ortalar (gürültü düşer, detay kalır).
    Döner: (görüntü, kullanılan kare sayısı)."""
    sirali = sorted(kareler, key=lambda k: -(k["kalite"] * (1 + k["net"] / 200)))
    ref = sirali[0]["img"]
    g0 = sirali[0]["gen"]
    rg = _gri(ref)
    dis = cv2.DISOpticalFlow_create(cv2.DISOPTICAL_FLOW_PRESET_MEDIUM)
    ys, xs = np.mgrid[0:B, 0:B].astype(np.float32)
    w0 = max(sirali[0]["kalite"], 1e-3)
    toplam, agirlik, n = ref.astype(np.float32) * w0, np.full((B, B, 1), w0, np.float32), 1
    for k in sirali[1:]:
        if not 0.6 * g0 <= k["gen"] <= 1.7 * g0:
            continue
        img = _renk_esle(k["img"], ref)
        akis = dis.calc(rg, _gri(img), None)
        hiz = cv2.remap(img, xs + akis[..., 0], ys + akis[..., 1], cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT)
        if _ncc(_gri(hiz), rg) < AKIS_ESIK:
            continue
        # piksel bazında güven: referansa yakın pikseller daha çok katkı verir (hayalet görüntü olmaz)
        fark = np.abs(hiz.astype(np.float32) - ref.astype(np.float32)).mean(2, keepdims=True)
        w = max(k["kalite"], 1e-3) * np.exp(-(fark / 25.0) ** 2)
        toplam += hiz.astype(np.float32) * w
        agirlik += w
        n += 1
    ort = np.clip(toplam / agirlik, 0, 255).astype(np.uint8)
    return iyilestir(ort, n), n


def iyilestir(img, n):
    """Hafif iyileştirme: az kare varsa gürültü azaltma + yüze göre ışık/kontrast düzeltme.
    Ek keskinleştirme YOK: kamera görüntüyü zaten sert keskinleştiriyor (koyu kontur izleri oradan)."""
    if n < 3:
        img = cv2.fastNlMeansDenoisingColored(img, None, 3, 3, 5, 15)
    return onarim.isik_duzelt(img)


# ------------------------------------------------------------------ hazırla (ağır, önbellekli)
def _gecis_hazirla(gun: Path, iz):
    """Bir geçiş için: kare imzaları, temizlik, birleşik yüz. Sonuç gecis/iz####.json'a yazılır."""
    on = gun / "gecis" / f"iz{iz['id']:04d}.json"
    if on.exists():
        d = json.loads(on.read_text(encoding="utf-8"))
        if d.get("gorsel_silindi"):           # saklama süresi doldu (saklama.py): fotoğraflar yok, yalnız imzalar
            return d if d.get("model") == MODEL and d.get("surum") == SURUM else dict(d, yeterli=False)
        if d.get("model") == MODEL and d.get("surum") == SURUM:
            if d["yeterli"] and d.get("gorsel") != GORSEL:
                _gorsel_yenile(gun, iz, d)
                on.write_text(json.dumps(d), encoding="utf-8")
            return d
    kareler = []
    for k in iz.get("k224", []):
        img = cv2.imread(str(gun / k["dosya"]))
        if img is not None:
            kareler.append(dict(k, img=img, imza=imza(img), net=netlik(img)))
    if len(kareler) >= 3:   # ana yüz: diğerlerine en çok benzeyen kare (medoid)
        E = np.stack([k["imza"] for k in kareler])
        medoid = E[int(np.argmax((E @ E.T).sum(1)))]
        temiz = [k for k in kareler if float(k["imza"] @ medoid) >= ESIKLER["temiz"]]
    else:
        temiz = kareler
    d = {"model": MODEL, "surum": SURUM, "id": iz["id"], "ilk_t": iz["ilk_t"], "son_t": iz["son_t"],
         "kare_sayisi": len(kareler), "atilan": len(kareler) - len(temiz),
         "yeterli": sum(k["gen"] >= MIN_GEN for k in temiz) >= MIN_KARE}
    if d["yeterli"]:
        img, n = kareleri_birlestir(temiz)
        d["resim"] = f"gecis/iz{iz['id']:04d}.png"
        cv2.imwrite(str(gun / d["resim"]), img)
        d["kullanilan"] = n
        d["kareler"] = [k["dosya"] for k in temiz]
        d["imzalar"] = [k["imza"].round(5).tolist() for k in temiz]
        d["kalite"] = float(sum(k["kalite"] for k in sorted(temiz, key=lambda k: -k["kalite"])[:5]))
        d["gorsel"] = GORSEL
    on.write_text(json.dumps(d), encoding="utf-8")
    return d


def _temiz_kareler(gun, iz, d):
    bilgi = {k["dosya"]: k for k in iz.get("k224", [])}
    kar = []
    for f in d["kareler"]:
        img = cv2.imread(str(gun / f))
        if img is not None and f in bilgi:
            kar.append(dict(bilgi[f], img=img, net=netlik(img)))
    return kar


def _gorsel_yenile(gun, iz, d):
    """İmzalara dokunmadan birleşik resmi yeni iyileştirme ile tekrar üretir."""
    kar = _temiz_kareler(gun, iz, d)
    if kar:
        img, d["kullanilan"] = kareleri_birlestir(kar)
        cv2.imwrite(str(gun / d["resim"]), img)
    d["gorsel"] = GORSEL
    d.pop("onarim", None)


def hazirla():
    gecisler, atlanan = [], 0
    for gun in sorted(p for p in KOK.iterdir() if (p / "izler.json").exists()):
        d = json.loads((gun / "izler.json").read_text(encoding="utf-8"))
        if isinstance(d, list) or not any("k224" in z for z in d["izler"]):
            continue                                   # eski biçim: kullanılmaz
        (gun / "gecis").mkdir(exist_ok=True)
        for iz in d["izler"]:
            if iz.get("silindi"):
                continue                               # kullanılmayacak: verisi silindi
            g = _gecis_hazirla(gun, iz)
            if not g["yeterli"]:
                atlanan += 1
                continue
            t = datetime.fromtimestamp(g["ilk_t"])
            bilgi = {k["dosya"]: k for k in iz.get("k224", [])}
            secili = [bilgi[k] for k in g["kareler"] if k in bilgi] or [{"gen": 0, "kalite": 0}]
            gen_max = max(k["gen"] for k in secili)
            kalite_max = max(k["kalite"] for k in secili)
            gecisler.append({
                "anahtar": f"{gun.name}#{g['id']}", "tarih": gun.name, "id": g["id"],
                "ilk_t": g["ilk_t"], "son_t": g["son_t"], "saat": f"{t:%d.%m %H:%M:%S}",
                "resim": f"{gun.name}/{g['resim']}" if g.get("resim") else None, "sakli": bool(g.get("gorsel_silindi")),
                "net": None, "kareler": [f"{gun.name}/{k}" for k in g["kareler"]],
                "kullanilan": g["kullanilan"], "atilan": g["atilan"], "kalite": g["kalite"],
                "gen": round(gen_max), "dusuk": gen_max < GOSTER_GEN or kalite_max < GOSTER_KALITE,
                "E": np.array(g["imzalar"], np.float32)})
    return gecisler, atlanan


# ------------------------------------------------------------------ düzenle (hafif)
def gecis_benzerlik(a, b):
    """İki geçişin kareleri arasındaki en iyi eşleşmelerin ortalaması (poz farkına dayanıklı)."""
    S = a["E"] @ b["E"].T
    k = max(1, min(S.size // 4, 6))
    return float(np.sort(S.ravel())[-k:].mean())


def oku(yol, bos):
    return json.loads(yol.read_text(encoding="utf-8")) if yol.exists() else bos


def benzerlik_matrisi(gecisler):
    """Tüm geçiş çiftleri için gecis_benzerlik (bir kez; etiket değişince tekrar gerekmez)."""
    n = len(gecisler)
    M = np.full((n, n), -1.0, np.float32)
    if not n:
        return M, np.zeros((0, 0), bool)
    E = np.concatenate([g["E"] for g in gecisler])
    sinir = np.cumsum([0] + [len(g["E"]) for g in gecisler])
    S = E @ E.T
    for i in range(n):
        for j in range(i + 1, n):
            b = S[sinir[i]:sinir[i + 1], sinir[j]:sinir[j + 1]].ravel()
            k = max(1, min(b.size // 4, 6))
            M[i, j] = M[j, i] = np.partition(b, b.size - k)[-k:].mean()
    ilk = np.array([g["ilk_t"] for g in gecisler]); son = np.array([g["son_t"] for g in gecisler])
    O = (ilk[:, None] <= son[None, :]) & (ilk[None, :] <= son[:, None])   # aynı anda görünenler
    np.fill_diagonal(O, False)
    return M, O


def grupla(gecisler, etiket, M, O):
    """Aynı isimle etiketlenenler tek grup; farklı isimler asla birleşmez; kullanılmayacaklar dışarıda.
    Etiketsiz geçişler benzerliğe göre (ortalama bağlantı) birleşir; aynı anda görünenler ayrı kalır."""
    uyeler, adlar, isimli = [], [], {}
    for i, g in enumerate(gecisler):
        e = etiket.get(g["anahtar"])
        if e == KULLANILMAYACAK:
            continue
        if e:
            if e not in isimli:
                isimli[e] = len(uyeler); uyeler.append([]); adlar.append(e)
            uyeler[isimli[e]].append(i)
        else:
            uyeler.append([i]); adlar.append(None)
    G = len(uyeler)
    if G:
        U = np.zeros((G, len(gecisler)), np.float32)
        for a, u in enumerate(uyeler):
            U[a, u] = 1
        T = U @ M @ U.T                       # grup çifti benzerlik toplamı
        C = U.sum(1)
        Y = (U @ O.astype(np.float32) @ U.T) > 0
        canli = np.ones(G, bool)
        while True:
            P = T / np.outer(C, C)
            adli = np.array([a is not None for a in adlar])
            yasak = Y | (adli[:, None] & adli[None, :]) | ~canli[:, None] | ~canli[None, :]
            np.fill_diagonal(yasak, True)
            P[yasak] = -9
            i, j = np.unravel_index(int(np.argmax(P)), P.shape)
            if P[i, j] <= ESIKLER["eslesme"]:
                break
            uyeler[i] += uyeler[j]; uyeler[j] = []
            adlar[i] = adlar[i] or adlar[j]
            T[i, :] += T[j, :]; T[:, i] += T[:, j]; C[i] += C[j]
            Y[i, :] |= Y[j, :]; Y[:, i] |= Y[:, j]
            canli[j] = False
    gruplar = [[gecisler[i] for i in sorted(u, key=lambda i: gecisler[i]["ilk_t"])]
               for a, u in enumerate(uyeler) if u]
    ad = {id(gr): next((etiket[g["anahtar"]] for g in gr if etiket.get(g["anahtar"])), None) for gr in gruplar}
    return sorted(gruplar, key=lambda gr: (ad[id(gr)] is None, ad[id(gr)] or "", -len(gr), gr[0]["ilk_t"]))


def oku(yol, bos):
    return json.loads(yol.read_text(encoding="utf-8")) if yol.exists() else bos


def duzenle(gecisler, atlanan, M, O):
    etiket = oku(ETIKETLER, {})
    kisiler = oku(KISILER, {"kisiler": []})["kisiler"]
    # görüntüsü çok kötü olan işaretsiz geçişler hiç gösterilmez (işaretlenmişler kalır)
    # saklama süresi dolan arşiv geçişleri (saklama.py) geçiş listesinde/geçmişte yok; imzaları tanımada kullanılmaya
    # devam eder, fotoğrafı saklanan tek profil resmi "kapaklar" olarak ayrı verilir
    gorunur = [not g.get("sakli") and g["resim"] for g in gecisler]
    tut = [i for i, g in enumerate(gecisler) if gorunur[i] and (not g["dusuk"] or etiket.get(g["anahtar"]))]
    gizlenen = sum(1 for i, g in enumerate(gecisler) if gorunur[i] and g["dusuk"] and not etiket.get(g["anahtar"]))
    kapaklar = {g["anahtar"]: g["resim"] for g in gecisler if g.get("sakli") and g["resim"]}
    gecisler = [gecisler[i] for i in tut]
    M, O = M[np.ix_(tut, tut)], O[np.ix_(tut, tut)]
    gruplar = grupla(gecisler, etiket, M, O)
    grup_no = {g["anahtar"]: n for n, gr in enumerate(gruplar, 1) for g in gr}
    # öneri: kişi başına, o kişiyle etiketlenmiş geçişlere en yüksek benzerlik
    sutun = {}
    for i, g in enumerate(gecisler):
        e = etiket.get(g["anahtar"])
        if e and e != KULLANILMAYACAK:
            sutun.setdefault(e, []).append(i)
    cikti = []
    for i, g in enumerate(gecisler):
        skor = [[e, round(float(M[i, js].max()), 2)] for e, js in sutun.items() if [j for j in js if j != i]]
        o = sorted((x for x in skor if x[1] >= ESIKLER["olasi"]), key=lambda x: -x[1])[:3]
        e = etiket.get(g["anahtar"])
        cikti.append({k: g[k] for k in ("anahtar", "tarih", "id", "saat", "ilk_t", "son_t", "resim", "net", "kareler", "kullanilan", "atilan", "gen", "dusuk")}
                     | {"grup": grup_no.get(g["anahtar"]), "etiket": e, "oneri": o,
                        "tanindi": o[0] if o and o[0][1] >= ESIKLER["tanima"] and not e else None})
    # sıralama: aynı gruptakiler art arda (kullanıcı benzerleri peş peşe görür)
    cikti.sort(key=lambda c: (c["grup"] or 10**6, c["anahtar"]))
    gecici = KOK / "gecisler.json.tmp"
    gecici.write_text(json.dumps({"model": MODEL, "esikler": ESIKLER, "atlanan": atlanan, "gizlenen": gizlenen, "gecisler": cikti, "kapaklar": kapaklar},
                                 ensure_ascii=False), encoding="utf-8")
    gecici.replace(KOK / "gecisler.json")
    return cikti, gruplar


_onbellek = None


def _imza_gunler():
    return tuple((p.name, (p / "izler.json").stat().st_mtime) for p in sorted(KOK.iterdir())
                 if (p / "izler.json").exists())


def calistir(yeniden_hazirla=None):
    """Geçişler ve benzerlik matrisi bellekte tutulur; sadece yeni/değişen gün olunca yeniden okunur.
    Etiket değişince sadece gruplama/öneri yapılır (hızlı)."""
    global _onbellek
    imza_ = _imza_gunler()
    if yeniden_hazirla or _onbellek is None or _onbellek[0] != imza_:
        gecisler, atlanan = hazirla()
        _onbellek = (imza_, gecisler, atlanan, *benzerlik_matrisi(gecisler))
    _, gecisler, atlanan, M, O = _onbellek
    return duzenle(gecisler, atlanan, M, O)


if __name__ == "__main__":
    cikti, gruplar = calistir()
    print(f"model {MODEL} · {len(cikti)} geçiş · {len(gruplar)} grup · atlanan {_onbellek[2]}")
    for c in cikti:
        print(f"  grup {c['grup']:>2}  {c['saat']}  #{c['id']:<3} {c['kullanilan']}/{len(c['kareler'])} kare"
              f"  -{c['atilan']}  etiket={c['etiket']}  öneri={c['oneri']}")
