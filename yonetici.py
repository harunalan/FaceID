"""Yönetici hesapları: komut satırı (sunucunun kendisinde, FaceID klasöründe çalıştırılır).
Arayüze kimse giremiyorsa (tek yönetici şifresini unuttu, hesap kilitlendi) kurtarma yolu budur. Şifreler ekrana yazılmaz.

Standart kullanıcılar arayüzdeki Kullanıcılar sayfasından eklenir ve atanır; buradan eklenen hesap yöneticidir.

    py yonetici.py liste
    py yonetici.py ekle <ad>          -> yeni yönetici (şifre sorulur)
    py yonetici.py sifre <ad>         -> şifreyi sıfırla + kilidi aç + açık oturumlarını kapat
    py yonetici.py kilit-ac <ad>      -> hatalı denemelerden kilitlenmiş hesabı aç
    py yonetici.py sil <ad>           -> yöneticiyi sil (son yönetici silinemez)

Çalışan sunucu değişikliği hemen görür (yeniden başlatmak gerekmez). Her işlem güvenlik kaydına yazılır.
"""
import getpass
import os
import sys

os.chdir(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.getcwd())
import guvenlik  # noqa: E402

KIM = f"komut satırı ({getpass.getuser()})"


def sifre_al(ad):
    for _ in range(3):
        s1 = getpass.getpass(f"{ad} için yeni şifre (en az {guvenlik.MIN_SIFRE} karakter, ekranda görünmez): ")
        hata = guvenlik.sifre_kurali(s1, ad)
        if hata:
            print("  " + hata)
            continue
        if getpass.getpass("Şifre (tekrar): ") != s1:
            print("  Şifreler aynı değil.")
            continue
        return s1
    sys.exit("Vazgeçildi.")


def main(a):
    if not a or a[0] not in ("liste", "ekle", "sifre", "kilit-ac", "sil") or (a[0] != "liste" and len(a) != 2):
        print(__doc__)
        return 2
    islem = a[0]
    try:
        if islem == "liste":
            L = guvenlik.liste()
            if not L:
                print("Yönetici yok. Arayüzü bu bilgisayardan açıp ilk yöneticiyi oluşturun ya da: python yonetici.py ekle <ad>")
            for y in L:
                print(f"{y['ad']:<24} {y['rol']:<10} son giriş: {y['son_giris'] or '-':<20} {'KİLİTLİ' if y['kilitli'] else ''}")
        elif islem == "ekle":
            ad = guvenlik.ad_dogrula(a[1])
            ilk = not guvenlik.liste()       # ilk hesabı kuran kişi kendi şifresini yazar: ilk girişte yeniden değiştirtme
            guvenlik.yonetici_ekle(ad, sifre_al(ad), ad if ilk else KIM)
            print(f"{ad} eklendi.")
        elif islem == "sifre":
            ad = guvenlik.sifre_belirle(a[1], sifre_al(a[1]), KIM)
            print(f"{ad}: şifre değişti, kilit açıldı, açık oturumları kapandı.")
        elif islem == "kilit-ac":
            guvenlik.kilit_ac(a[1], KIM)
            print("Kilit açıldı.")
        elif islem == "sil":
            if input(f"{a[1]} silinsin mi? (evet/hayır): ").strip().lower() != "evet":
                return 1
            guvenlik.yonetici_sil(a[1], KIM)
            print("Silindi.")
    except ValueError as e:
        print("Hata:", e)
        return 1
    return 0


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except (AttributeError, ValueError):
        pass
    sys.exit(main(sys.argv[1:]))
