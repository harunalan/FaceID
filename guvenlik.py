"""Yönetici girişi ve oturum güvenliği.

- Yöneticiler: guvenlik/yoneticiler.json (data/ DIŞINDA: web sunucusu bu klasörü hiçbir zaman sunmaz, pakete de girmez).
  Şifreler düz metin tutulmaz: scrypt (n=2^15, r=8, p=1) + kişiye özel 16 baytlık rastgele tuz.
- Roller: "yonetici" her şeyi görür ve değiştirir. "standart" yalnız kendisine atanan kameraları izler ve atanan
  kapıları elle açar. Rol ve atamalar aynı dosyadadır, her istekte yeniden okunur (değişiklik anında geçerli). Rol alanı olmayan
  eski hesap yöneticidir; tanınmayan rol değeri hiçbir yetki vermez. Neye izin verildiği galeri.py'dedir (varsayılan: ret).
- Oturum: 256 bitlik rastgele belirteç, tarayıcıda yalnızca HttpOnly + SameSite=Strict çerezde; sunucuda sadece SHA-256
  özeti tutulur (bellekte). Mutlak süre FACEID_OTURUM_SAAT, hareketsizlik FACEID_BOSTA_DAKIKA. Oturum açıldığı IP'ye
  bağlıdır. Şifre değişince / yönetici silinince o kişinin diğer oturumları kapanır (yonetici.py ile yapılsa da).
- Kaba kuvvet: kullanıcı adı başına KILIT_HATA hatalı denemede KILIT_DAKIKA kilit (dosyada: sunucu yeniden başlasa da
  sürer); IP başına IP_PENCERE içinde IP_HATA hatalı denemede o IP'den giriş engellenir. Bilinmeyen kullanıcı adında da
  aynı süre harcanır ve aynı mesaj verilir (kullanıcı adı tahmin edilemez).
- Şifre kuralı (NIST 800-63B): en az 12, en çok 128 karakter; kullanıcı adını içeremez; yaygın / tek düze şifreler red.
- Denetim kaydı: data/log/guvenlik.jsonl (giriş, hatalı giriş, kilit, çıkış, yönetici ekle/sil, şifre değişimi ve
  arayüzden yapılan her değişiklik). Şifre ya da belirteç asla yazılmaz.
"""
import base64
import hashlib
import hmac
import json
import re
import secrets
import threading
import time
from datetime import datetime
from pathlib import Path

import ayarlar

KLASOR = Path("guvenlik")
DOSYA = KLASOR / "yoneticiler.json"
DENETIM = Path("data/log/guvenlik.jsonl")
DENETIM_MAX = 5 * 1024 * 1024                  # bu boyutu geçince .1 olarak saklanır, yenisi başlar

OTURUM_SAAT = ayarlar.tamsayi("FACEID_OTURUM_SAAT")
BOSTA_DAKIKA = ayarlar.tamsayi("FACEID_BOSTA_DAKIKA")
if not (1 <= OTURUM_SAAT <= 24 and 5 <= BOSTA_DAKIKA <= 24 * 60):
    raise ValueError(".env: FACEID_OTURUM_SAAT 1-24, FACEID_BOSTA_DAKIKA 5-1440 olmalı")
KILIT_HATA, KILIT_DAKIKA = 5, 15
IP_HATA, IP_PENCERE = 20, 15 * 60
MIN_SIFRE, MAX_SIFRE = 10, 128
MAX_YONETICI, MAX_OTURUM_KISI = 200, 10      # hesap sayısı (yönetici + standart)
ROLLER = ("yonetici", "standart")
AD_DESEN = re.compile(r"[0-9A-Za-zçğıöşüÇĞİÖŞÜ._-]{3,32}")
_SCRYPT = {"n": 2 ** 15, "r": 8, "p": 1}
YAYGIN = {"123456789012", "1234567890123", "12345678901234", "123456789123", "qwertyuiopas", "qwerty123456",
          "password1234", "password12345", "passwordpassword", "sifre1234567", "sifresifre12", "parola123456",
          "parolaparola", "faceid123456", "faceidfaceid", "admin1234567", "adminadmin12", "yonetici1234",
          "yönetici1234", "111111111111", "000000000000", "abcdefghijkl", "abc123456789", "iloveyou1234",
          "welcome12345", "letmein12345", "changeme1234", "faceid1234567", "asdfghjklşi1"}

_kilit = threading.RLock()
_giris_kilit = threading.Lock()          # girişler sırayla denenir (yavaş şifre özeti _kilit'i tutmaz)
_oturumlar = {}            # sha256(belirteç) -> {"ad","bas","son","ip","csrf","surum"}
_ip_hata = {}              # ip -> [zaman, ...]
_ip_yazildi = {}           # ip -> engelin kayda son yazıldığı an
_bilinmeyen_hata = {}      # bilinmeyen kullanıcı adı -> {"hatali", "kilit_bitis"} (kullanıcı adı tahminine karşı)
_onbellek = {"mtime": None, "veri": None}
_sahte_ozet = None


# ------------------------------------------------------------------ şifre özeti
def ozet(sifre):
    tuz = secrets.token_bytes(16)
    dk = hashlib.scrypt(sifre.encode("utf-8"), salt=tuz, maxmem=64 * 1024 * 1024, dklen=32, **_SCRYPT)
    return "scrypt${n}${r}${p}${t}${d}".format(**_SCRYPT, t=base64.b64encode(tuz).decode(), d=base64.b64encode(dk).decode())


def _ozet_dogru(kayitli, sifre):
    try:
        tur, n, r, p, t, d = kayitli.split("$")
        if tur != "scrypt":
            return False
        dk = hashlib.scrypt(sifre.encode("utf-8"), salt=base64.b64decode(t), n=int(n), r=int(r), p=int(p),
                            maxmem=64 * 1024 * 1024, dklen=len(base64.b64decode(d)))
        return hmac.compare_digest(dk, base64.b64decode(d))
    except (ValueError, TypeError):
        return False


def _sahte_kontrol(sifre):
    """Bilinmeyen / kilitli kullanıcıda da aynı süreyi harca (yanıt süresinden kullanıcı adı anlaşılmasın)."""
    global _sahte_ozet
    if _sahte_ozet is None:
        _sahte_ozet = ozet(secrets.token_urlsafe(16))
    _ozet_dogru(_sahte_ozet, sifre)


def sifre_kurali(sifre, ad=""):
    """Uygun değilse açıklama döner, uygunsa None."""
    if not isinstance(sifre, str):
        return "Şifre gerekli."
    if len(sifre) < MIN_SIFRE:
        return f"Şifre en az {MIN_SIFRE} karakter olmalı (uzun bir cümle de olur)."
    if len(sifre) > MAX_SIFRE:
        return f"Şifre en çok {MAX_SIFRE} karakter olabilir."
    k = sifre.casefold()
    if ad and ad.casefold() in k:
        return "Şifre kullanıcı adını içeremez."
    if len(set(k)) < 5:
        return "Şifre çok tek düze (en az 5 farklı karakter kullanın)."
    if k in YAYGIN or any(k.startswith(y[:10]) for y in ("1234567890", "qwertyuiop", "abcdefghij")):
        return "Bu şifre çok yaygın, başka bir şifre seçin."
    return None


# ------------------------------------------------------------------ yönetici dosyası
def _oku():
    with _kilit:
        try:
            m = DOSYA.stat().st_mtime_ns
        except OSError:
            return {"surum": 1, "yoneticiler": []}
        if _onbellek["mtime"] != m:
            _onbellek["veri"] = json.loads(DOSYA.read_text(encoding="utf-8"))
            _onbellek["mtime"] = m
        return json.loads(json.dumps(_onbellek["veri"]))      # kopya


def _yaz(d):
    with _kilit:
        KLASOR.mkdir(exist_ok=True)
        t = DOSYA.with_suffix(".tmp")
        t.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
        t.replace(DOSYA)
        _onbellek["mtime"] = None


def _bul(d, ad):
    a = (ad or "").casefold()
    return next((y for y in d["yoneticiler"] if y["ad"].casefold() == a), None)


def rol(y):
    """Rol alanı olmayan (eski) hesap yönetici; bilinmeyen değer en dar rol sayılır."""
    return "yonetici" if y.get("rol", "yonetici") == "yonetici" else "standart"


def _atama(y, tur):
    v = y.get(tur)
    return [x for x in v if isinstance(x, str)] if rol(y) == "standart" and isinstance(v, list) else []


def _yonetici_sayisi(d):
    return sum(rol(y) == "yonetici" for y in d["yoneticiler"])


def _simdi():
    return datetime.now().isoformat(timespec="seconds")


def ad_dogrula(ad):
    ad = (ad or "").strip() if isinstance(ad, str) else ""
    if not AD_DESEN.fullmatch(ad):
        raise ValueError("Kullanıcı adı 3-32 karakter olmalı; harf, rakam, nokta, alt çizgi ve tire kullanılabilir.")
    return ad


def _degismeli(kim, ad):
    """Şifreyi kişinin kendisi değil başkası (başka yönetici, komut satırı, kurulum) belirlediyse ilk girişte değiştirmeli."""
    return str(kim).casefold() != str(ad).casefold()


def yonetici_ekle(ad, sifre, kim, ip="-", gecici=False, rolu="yonetici", kameralar=(), kapilar=()):
    """gecici=True: sadece sunucuda elle verilen başlangıç şifresi; şifre kuralına bakılmaz, ilk girişte değiştirmek zorunlu."""
    if rolu not in ROLLER:
        raise ValueError("Geçersiz rol.")
    with _kilit:
        ad = ad_dogrula(ad)
        hata = None if gecici else sifre_kurali(sifre, ad)
        if hata:
            raise ValueError(hata)
        d = _oku()
        if _bul(d, ad):
            raise ValueError("Bu kullanıcı adı zaten var.")
        if len(d["yoneticiler"]) >= MAX_YONETICI:
            raise ValueError(f"En çok {MAX_YONETICI} kullanıcı olabilir.")
        d["yoneticiler"].append({"ad": ad, "rol": rolu, "kameralar": list(kameralar) if rolu == "standart" else [],
                                 "kapilar": list(kapilar) if rolu == "standart" else [], "hash": ozet(sifre), "olusturma": _simdi(), "olusturan": kim,
                                 "sifre_tarihi": _simdi(), "surum": secrets.token_hex(8), "son_giris": None, "hatali": 0, "kilit_bitis": 0,
                                 "degismeli": gecici or _degismeli(kim, ad)})
        _yaz(d)
        denetim("yonetici_eklendi", ad=kim, ip=ip, hedef=ad, islem=rolu)
        return ad


def atama_ayarla(ad, rolu, kameralar, kapilar, kim, ip="-"):
    """Rol ve atanan kamera / kapılar. Atama değişikliği açık oturumda da hemen geçerlidir; rol değişince oturumlar kapanır."""
    if rolu not in ROLLER:
        raise ValueError("Geçersiz rol.")
    with _kilit:
        d = _oku()
        y = _bul(d, ad)
        if not y:
            raise ValueError("Kullanıcı bulunamadı.")
        eski = rol(y)
        if eski == "yonetici" and rolu != "yonetici" and _yonetici_sayisi(d) == 1:
            raise ValueError("Son yönetici standart kullanıcı yapılamaz.")
        st = rolu == "standart"
        y.update(rol=rolu, kameralar=list(kameralar) if st else [], kapilar=list(kapilar) if st else [])
        if eski != rolu:
            y["surum"] = secrets.token_hex(8)
        _yaz(d)
        if eski != rolu:
            kisi_oturumlarini_kapat(y["ad"])
        denetim("atama_degisti", ad=kim, ip=ip, hedef=y["ad"],
                islem=rolu + (f" · kamera {len(y['kameralar'])}, kapı {len(y['kapilar'])}" if st else ""))


def atama_temizle(tur, kimlik):
    """Silinen kamera / kapı atamalardan da çıkar: aynı kimlikle sonradan eklenen cihaz kimseye kendiliğinden açılmasın."""
    with _kilit:
        d = _oku()
        degisen = [y for y in d["yoneticiler"] if kimlik in (y.get(tur) or [])]
        for y in degisen:
            y[tur] = [x for x in y[tur] if x != kimlik]
        if degisen:
            _yaz(d)


def yonetici_sil(ad, kim, ip="-"):
    with _kilit:
        d = _oku()
        y = _bul(d, ad)
        if not y:
            raise ValueError("Kullanıcı bulunamadı.")
        if rol(y) == "yonetici" and _yonetici_sayisi(d) == 1:
            raise ValueError("Son yönetici silinemez (önce başka bir yönetici ekleyin).")
        d["yoneticiler"].remove(y)
        _yaz(d)
        kisi_oturumlarini_kapat(y["ad"])
        denetim("yonetici_silindi", ad=kim, ip=ip, hedef=y["ad"])


def sifre_belirle(ad, yeni, kim, ip="-", haric=None):
    """Şifreyi yeniler, kilidi açar, kişinin oturumlarını kapatır (haric: kendi şifresini değiştirenin bu oturumu açık kalır).
    Başka süreçten (yonetici.py) değişince sunucudaki oturumlar "surum" tutmadığı için kendiliğinden düşer."""
    with _kilit:
        d = _oku()
        y = _bul(d, ad)
        if not y:
            raise ValueError("Kullanıcı bulunamadı.")
        hata = sifre_kurali(yeni, y["ad"])
        if hata:
            raise ValueError(hata)
        if _ozet_dogru(y["hash"], yeni):
            raise ValueError("Yeni şifre eskisiyle aynı olamaz.")
        y.update(hash=ozet(yeni), sifre_tarihi=_simdi(), surum=secrets.token_hex(8), hatali=0, kilit_bitis=0,
                 degismeli=_degismeli(kim, y["ad"]))
        _yaz(d)
        kisi_oturumlarini_kapat(y["ad"], haric)
        oturumu_yenile(haric, y["ad"]) if haric else None
        denetim("sifre_degisti", ad=kim, ip=ip, hedef=y["ad"])
        return y["ad"]


def kilit_ac(ad, kim, ip="-"):
    with _kilit:
        d = _oku()
        y = _bul(d, ad)
        if not y:
            raise ValueError("Kullanıcı bulunamadı.")
        y.update(hatali=0, kilit_bitis=0)
        _yaz(d)
        denetim("kilit_acildi", ad=kim, ip=ip, hedef=y["ad"])


def sifre_dogru(ad, sifre):
    """Önemli işlemlerden önce yeniden doğrulama (oturum açık olsa da)."""
    y = _bul(_oku(), ad)
    if not y or not isinstance(sifre, str) or len(sifre) > MAX_SIFRE:
        _sahte_kontrol(sifre if isinstance(sifre, str) else "")
        return False
    return _ozet_dogru(y["hash"], sifre)


def liste():
    d = _oku()
    simdi = time.time()
    with _kilit:
        acik = {}
        for k in list(_oturumlar):                       # süresi dolmuşları temizle, geçerlileri say
            o = _oturumlar[k]
            y = _bul(d, o["ad"])
            if (simdi - o["bas"] > OTURUM_SAAT * 3600 or simdi - o["son"] > BOSTA_DAKIKA * 60
                    or y is None or y.get("surum") != o["surum"]):
                del _oturumlar[k]
                continue
            acik[o["ad"].casefold()] = acik.get(o["ad"].casefold(), 0) + 1
    return [{"ad": y["ad"], "rol": rol(y), "kameralar": _atama(y, "kameralar"), "kapilar": _atama(y, "kapilar"), "olusturma": y["olusturma"], "olusturan": y.get("olusturan"), "son_giris": y.get("son_giris"),
             "sifre_tarihi": y.get("sifre_tarihi"), "kilitli": y.get("kilit_bitis", 0) > simdi, "degismeli": bool(y.get("degismeli")),
             "oturum": acik.get(y["ad"].casefold(), 0)} for y in d["yoneticiler"]]


# ------------------------------------------------------------------ giriş / oturum
def _ip_engelli(ip, simdi):
    L = [t for t in _ip_hata.get(ip, []) if simdi - t < IP_PENCERE]
    _ip_hata[ip] = L
    return len(L) >= IP_HATA


def giris(ad, sifre, ip):
    """Döner: (belirteç, csrf, ad) ya da ValueError (kullanıcıya gösterilecek, kullanıcı adının varlığını belli etmez).
    Şifre özeti bilerek yavaştır; oturum kilidi dışında hesaplanır ki art arda giriş denemeleri açık oturumları bekletmesin."""
    ad = ad if isinstance(ad, str) else ""
    sifre = sifre if isinstance(sifre, str) else ""
    with _giris_kilit:
        simdi = time.time()
        if len(_ip_hata) > 5000:                  # çok sayıda adresten denemeyle belleği şişirmeye karşı
            for i in [i for i, L in _ip_hata.items() if not L or simdi - L[-1] > IP_PENCERE]:
                del _ip_hata[i]
        if _ip_engelli(ip, simdi):                # engelli adres için şifre hesaplanmaz, kayda dakikada bir yazılır
            if simdi - _ip_yazildi.get(ip, 0) > 60:
                if len(_ip_yazildi) > 5000:
                    _ip_yazildi.clear()
                _ip_yazildi[ip] = simdi
                denetim("giris_engellendi_ip", ad=ad[:40], ip=ip)
            raise ValueError(f"Bu bilgisayardan çok fazla hatalı deneme yapıldı. {IP_PENCERE // 60} dakika sonra tekrar deneyin.")
        ilk = _bul(_oku(), ad) if len(sifre) <= MAX_SIFRE else None
        if ilk and ilk.get("kilit_bitis", 0) <= simdi:
            dogru = _ozet_dogru(ilk["hash"], sifre)
        else:
            _sahte_kontrol(sifre)
            dogru = False
        with _kilit:
            d = _oku()
            y = _bul(d, ad) if ilk else None
            if y is None or y["hash"] != ilk["hash"]:      # hesap bu arada silindi / şifresi değişti
                dogru = False
            if len(_bilinmeyen_hata) > 5000:          # rastgele adlarla belleği şişirmeye karşı
                _bilinmeyen_hata.clear()
            sayac = y if y is not None else _bilinmeyen_hata.setdefault(ad.casefold()[:40], {"hatali": 0, "kilit_bitis": 0})
            if sayac.get("kilit_bitis", 0) > simdi:
                denetim("giris_kilitli", ad=ad[:40], ip=ip)
                _ip_hata.setdefault(ip, []).append(simdi)
                kalan = int((sayac["kilit_bitis"] - simdi) // 60) + 1
                raise ValueError(f"Çok fazla hatalı deneme: bu hesap {kalan} dakika kilitli. Gerekirse bir yönetici kilidi açabilir.")
            if not dogru:
                _ip_hata.setdefault(ip, []).append(simdi)
                sayac["hatali"] = sayac.get("hatali", 0) + 1
                kilitlendi = sayac["hatali"] >= KILIT_HATA
                if kilitlendi:
                    sayac.update(hatali=0, kilit_bitis=simdi + KILIT_DAKIKA * 60)
                if y is not None:
                    _yaz(d)
                denetim("giris_hatali", ad=ad[:40], ip=ip, kilitlendi=kilitlendi or None)
                if kilitlendi:
                    raise ValueError(f"Çok fazla hatalı deneme: hesap {KILIT_DAKIKA} dakika kilitlendi.")
                raise ValueError("Kullanıcı adı veya şifre hatalı.")
            y.update(hatali=0, kilit_bitis=0, son_giris=_simdi())
            _yaz(d)
            belirtec, csrf = oturum_ac(y, ip)
            denetim("giris", ad=y["ad"], ip=ip)
            return belirtec, csrf, y["ad"]


def oturum_ac(y, ip):
    with _kilit:
        simdi = time.time()
        kendi = sorted(((k, o) for k, o in _oturumlar.items() if o["ad"].casefold() == y["ad"].casefold()), key=lambda x: x[1]["son"])
        for k, _ in kendi[:max(0, len(kendi) - MAX_OTURUM_KISI + 1)]:      # en eski oturumlar kapanır
            del _oturumlar[k]
        belirtec = secrets.token_urlsafe(32)
        csrf = secrets.token_urlsafe(32)
        _oturumlar[hashlib.sha256(belirtec.encode()).hexdigest()] = {
            "ad": y["ad"], "bas": simdi, "son": simdi, "ip": ip, "csrf": csrf, "surum": y.get("surum")}
        return belirtec, csrf


def oturum(belirtec, ip):
    """Geçerli oturum (kopya) ya da None. Geçerliyse son etkinlik zamanını yeniler."""
    if not belirtec or len(belirtec) > 100:
        return None
    k = hashlib.sha256(belirtec.encode()).hexdigest()
    simdi = time.time()
    with _kilit:
        o = _oturumlar.get(k)
        if not o:
            return None
        y = _bul(_oku(), o["ad"])
        bitti = (simdi - o["bas"] > OTURUM_SAAT * 3600 or simdi - o["son"] > BOSTA_DAKIKA * 60 or o["ip"] != ip
                 or y is None or y.get("surum") != o["surum"])
        if bitti:
            del _oturumlar[k]
            return None
        o["son"] = simdi
        return dict(o, bitis=o["bas"] + OTURUM_SAAT * 3600, degismeli=bool(y.get("degismeli")), rol=rol(y),
                    kameralar=_atama(y, "kameralar"), kapilar=_atama(y, "kapilar"))


def oturum_bak(belirtec, ip):
    """Açık bir yayın sürerken denetim: oturum() gibi, ama son etkinlik zamanını YENİLEMEZ (açık unutulan yayın oturumu
    ayakta tutmasın). Çıkış, süre sonu, silme ve atama değişikliğinde yayın birkaç saniyede kesilir."""
    with _kilit:
        k = hashlib.sha256((belirtec or "").encode()).hexdigest()
        son = _oturumlar[k]["son"] if k in _oturumlar else None
        o = oturum(belirtec, ip)
        if o:
            _oturumlar[k]["son"] = son
        return o


def oturum_kapat(belirtec):
    with _kilit:
        o = _oturumlar.pop(hashlib.sha256((belirtec or "").encode()).hexdigest(), None)
    return o


def kisi_oturumlarini_kapat(ad, haric=None):
    h = hashlib.sha256(haric.encode()).hexdigest() if haric else None
    with _kilit:
        for k in [k for k, o in _oturumlar.items() if o["ad"].casefold() == ad.casefold() and k != h]:
            del _oturumlar[k]


def onay_hatasi(belirtec):
    """Açık oturumda önemli işlem için girilen şifre yanlış. 5. yanlışta oturum kapanır (çalınan oturumla şifre denenmesin).
    Döner: oturum kapandıysa True."""
    with _kilit:
        k = hashlib.sha256((belirtec or "").encode()).hexdigest()
        o = _oturumlar.get(k)
        if not o:
            return True
        o["onay_hata"] = o.get("onay_hata", 0) + 1
        if o["onay_hata"] >= KILIT_HATA:
            del _oturumlar[k]
            return True
        return False


def oturumu_yenile(belirtec, ad):
    """Kendi şifresini değiştiren yöneticinin bu oturumu açık kalsın (yeni şifre tarihine bağlanır)."""
    y = _bul(_oku(), ad)
    with _kilit:
        o = _oturumlar.get(hashlib.sha256((belirtec or "").encode()).hexdigest())
        if o and y:
            o["surum"] = y.get("surum")


# ------------------------------------------------------------------ denetim kaydı
def denetim(olay, **alan):
    kayit = {"zaman": _simdi(), "olay": olay, **{k: v for k, v in alan.items() if v is not None}}
    try:
        DENETIM.parent.mkdir(parents=True, exist_ok=True)
        with _kilit:
            if DENETIM.exists() and DENETIM.stat().st_size > DENETIM_MAX:
                DENETIM.replace(DENETIM.with_suffix(".jsonl.1"))
            with open(DENETIM, "a", encoding="utf-8") as f:
                f.write(json.dumps(kayit, ensure_ascii=False) + "\n")
    except OSError:
        pass


def son_denetim(n=60):
    try:
        satirlar = DENETIM.read_text(encoding="utf-8").splitlines()[-n:]
    except OSError:
        return []
    sonuc = []
    for s in reversed(satirlar):
        try:
            sonuc.append(json.loads(s))
        except ValueError:
            pass
    return sonuc
