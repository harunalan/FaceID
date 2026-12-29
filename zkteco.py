"""ZKTeco kapıları: cihazla doğrudan TCP 4370 bağlantısı (ara yazılım gerekmez).

Protokol: geçiş paneli (C3 / inBio) protokolü; eski "standalone" protokol kullanılmaz. Kaynak: github.com/vwout/zkaccess-c3-py.
    çerçeve: AA | sürüm 01, komut, boy(2) | oturum(2), sıra(2), veri | CRC-16 | 55

Cihazlar sayfasından eklenen "tur": "zkteco" kapılar bunu kullanır. Akış: bağlan (varsa haberleşme şifresiyle) -> seri
numarasını oku -> kayıttakiyle aynıysa kapıyı aç -> çık. Cihaza ayar yazan, kullanıcı/kayıt silen komut yoktur.
IP ve şifre yalnız şifreli dosyada durur (kamera_sifre.py); hata metinlerine ve günlüğe yazılmaz.

    py zkteco.py    -> bağlantı testi: IP ve şifre ekrandan sorulur, kaydedilmez; KAPI AÇMAZ
"""
import socket
import struct

PORT = 4370
ZAMAN_SN = 3                       # bağlanma ve her yanıt için en çok
ACIK_SN = 3                        # kapının açık tutulacağı süre (1-254; 0 ve 255 özel anlamlı, KULLANMA: 255 kapıyı sürekli açık bırakır)
BAGLAN, CIKIS, AYAR_OKU, KONTROL = 0x76, 0x02, 0x04, 0x05
TAMAM, HATA = 0xC8, 0xC9
SIFRE_YANLIS = -14                 # hata yanıtının son baytı
KAPI_AC = bytes((1, 1, 1, ACIK_SN, 0))   # çıkış aç, 1 numaralı kapı (cihazlar tek kapılı), kapı kilidi, süre sn, ayrılmış
ILK = 0xFEFE                       # bağlanırken oturum ve ilk sıra numarası


class ZkHata(ValueError):
    """Kullanıcıya olduğu gibi gösterilebilen hata."""


def _crc(b):
    c = 0
    for x in b:
        c ^= x
        for _ in range(8):
            c = (c >> 1) ^ 0xA001 if c & 1 else c >> 1
    return c


class Cihaz:
    """with Cihaz(ip, sifre) as c: ...   Şifre bir kez denenir (cihaz kilitlenmesin)."""

    def __init__(self, ip, sifre="", port=PORT):
        self.adres, self.sifre = (ip, port), str(sifre or "")
        self.s, self.oturum, self.sira = None, ILK, ILK

    def __enter__(self):
        try:
            self.s = socket.create_connection(self.adres, ZAMAN_SN)
        except OSError:
            raise ZkHata("Cihaza ulaşılamadı. IP adresini, cihazın açık ve ağa bağlı olduğunu kontrol edin.") from None
        try:
            self.s.settimeout(ZAMAN_SN)
            kod, v = self.gonder(BAGLAN, self.sifre.encode("ascii"))
            if kod != TAMAM:
                if v == SIFRE_YANLIS:
                    raise ZkHata("Cihaz haberleşme şifresini kabul etmedi." if self.sifre else "Cihaz haberleşme şifresi istiyor.")
                raise ZkHata(f"Cihaz bağlantıyı kabul etmedi (yanıt {v}).")
        except BaseException:
            self.s.close()
            raise
        return self

    def __exit__(self, *_):
        try:
            self.gonder(CIKIS)
        except (OSError, ValueError):
            pass
        self.s.close()

    def _al(self, n):
        b = b""
        while len(b) < n:
            p = self.s.recv(n - len(b))
            if not p:
                raise ZkHata("Cihaz bağlantıyı kapattı.")
            b += p
        return b

    def gonder(self, komut, veri=b""):
        """Döner: (TAMAM, veri) ya da (HATA, hata numarası)."""
        g = struct.pack("<2BH2H", 1, komut, len(veri) + 4, self.oturum, self.sira) + veri
        self.sira = (self.sira + 1) & 0xFFFF
        try:
            self.s.sendall(b"\xaa" + g + struct.pack("<H", _crc(g)) + b"\x55")
            bas = self._al(5)
            if bas[0] != 0xAA:
                raise ZkHata("Bu adresteki cihaz ZKTeco kapı protokolüyle yanıt vermiyor.")
            boy = struct.unpack("<H", bas[3:])[0]
            son = self._al(boy + 3)
        except OSError:
            raise ZkHata("Cihazdan yanıt gelmedi.") from None
        v = son[:boy]
        if son[-1] != 0x55 or struct.unpack("<H", son[boy:boy + 2])[0] != _crc(bas[1:] + v):
            raise ZkHata("Cihazdan bozuk yanıt geldi.")
        if bas[2] == HATA:
            return HATA, struct.unpack("b", v[-1:])[0] if v else 0
        if bas[2] != TAMAM or len(v) < 4:
            raise ZkHata("Cihazdan beklenmeyen yanıt geldi.")
        oturum = struct.unpack("<H", v[:2])[0]
        if komut == BAGLAN:
            self.oturum = oturum
        elif oturum != self.oturum:
            raise ZkHata("Cihazdan beklenmeyen yanıt geldi.")
        return TAMAM, v[4:]

    def oku(self, ad):
        kod, v = self.gonder(AYAR_OKU, ad.encode("ascii"))
        if kod != TAMAM:
            return ""
        for p in v.split(b"\0")[0].decode("ascii", "replace").split(","):
            a, _, d = p.partition("=")
            if a.strip().lstrip("~") == ad.lstrip("~"):
                return d.strip()[:60]
        return ""

    def seri(self):
        s = self.oku("~SerialNumber")
        if not s:
            raise ZkHata("Cihazın seri numarası okunamadı; doğru cihaz olduğu anlaşılamadığı için devam edilmedi.")
        return s


def bilgi(ip, sifre="", port=PORT):
    """Bağlanıp cihazı tanır. Kapı açmaz."""
    with Cihaz(ip, sifre, port) as c:
        b = {"seri": c.seri(), "model": "", "surum": ""}
        try:                                   # model ve sürüm yalnız bilgi: okunamazsa kapı yine eklenir
            b["model"] = c.oku("DeviceName")
            b["surum"] = c.oku("FirmVer")
        except ZkHata:
            pass
        return b


def kapi_ac(ip, sifre, seri, port=PORT):
    """Kapıyı ACIK_SN saniye açar. Bağlanılan cihazın seri numarası kayıttakinden farklıysa (IP başka cihaza geçmiş) açmaz."""
    if not seri:
        raise ZkHata("Kapının seri numarası kayıtlı değil; kapıyı silip yeniden ekleyin.")
    with Cihaz(ip, sifre, port) as c:
        if c.seri() != seri:
            raise ZkHata("Bu adreste artık başka bir cihaz var; kapıya komut gönderilmedi.")
        kod, v = c.gonder(KONTROL, KAPI_AC)
        if kod != TAMAM:
            raise ZkHata(f"Cihaz kapı açma komutunu kabul etmedi (yanıt {v}).")
    return {"yanit": "0000"}


if __name__ == "__main__":
    import getpass
    import ipaddress
    try:
        ip = input("Cihazın IP adresi: ").strip()
        print("\x1b[1A\x1b[2K", end="")          # yazılan IP ekranda kalmasın
        b = bilgi(str(ipaddress.IPv4Address(ip)), getpass.getpass("Haberleşme şifresi (yoksa boş, yazarken görünmez): ").strip())
        print(f"Model: {b['model'] or '-'}\nSürüm: {b['surum'] or '-'}\nSONUÇ: Bağlantı başarılı. Kapıya komut gönderilmedi.")
    except ZkHata as e:
        print("SONUÇ: Olmadı.", e)
    except ValueError:
        print("SONUÇ: IP adresi ya da şifre geçersiz.")
