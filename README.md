# FaceID

Kameradan geçen kişileri tanıyan, geçişleri kaydeden ve istenirse yetkili kişi için kapıyı açan yerel sistem.
Bulut kullanmaz: görüntüler, yüzler ve kayıtlar yalnız kurulu olduğu bilgisayarda durur.

*FaceID is a self-hosted face-recognition access system for Windows (RTSP/USB cameras, HTTP door relays, ZKTeco panels). The interface is in Turkish.*

## Özellikler

- **Kamera:** IP kamera ve NVR (RTSP), Luxriot EVO ya da ikisi birden (biri kesilirse diğeri); USB ve MJPEG; ana kameraya ek 8 kameraya kadar
- **Tanıma:** kişi bulma, takip, çizgi geçişi ve yüz tanıma; ekran kartı gerekmez
- **Kapı:** HTTP isteği alan her röle (Shelly, ESP32, Home Assistant ...) ve ZKTeco geçiş panelleri (TCP 4370). Kapı bağlamadan yalnız kayıt için de kullanılır
- **Yetki:** kişi × kapı yetkisi, departmanlar, kapı bazlı gün ve saatler, misafir için tarih aralığı
- **Kullanıcılar:** yönetici ve standart hesap; standart kullanıcı yalnız atanan kameraları izler, atanan kapıları açar
- **Güvenlik:** kamera ve kapı bilgileri şifreli saklanır (Windows DPAPI); hatalı girişte hesap kilidi, ağ erişiminde zorunlu HTTPS
- **Yönetim ekranı:** canlı ve çoklu görüntü, geçiş kayıtları, kişiler, cihazlar, içinde Türkçe sistem rehberi

## Gerekenler

- Windows 10/11 ya da Windows Server
- [Python 3.11](https://www.python.org/downloads/) (3.10 ve üstü)
- 4 çekirdek ve 8 GB bellek önerilir
- Kurulumda internet (paketler ve ~297 MB model dosyası)

## Kurulum

1. Depoyu indirin (**Code → Download ZIP**) ve bir klasöre açın.
2. Klasörde PowerShell açıp çalıştırın:

   ```powershell
   powershell -ExecutionPolicy Bypass -File kurulum.ps1
   ```

   Betik paketleri ve modelleri kurar, ilk yönetici hesabını oluşturur ve sistemi başlatır. Bilgisayar açıldığında kendiliğinden başlaması istenmiyorsa sonuna `-GorevYok` ekleyin.
3. Tarayıcıda <http://127.0.0.1:8770/> adresini açıp yönetici hesabıyla girin.

### Kamerayı bağlama

- **IP kamera:** Cihazlar sayfasında **Kamerayı bağla**; IP adresini, kullanıcı adını ve şifreyi yazın. Yayın adresi kendiliğinden bulunur.
- **Luxriot EVO:** önce Cihazlar > Luxriot sunucusu, sonra kamerayı listeden seçin. IP ile birlikte bağlanırsa biri kesilince diğeri sürer.
- **USB kamera, MJPEG ya da deneme videosu:** `.env` dosyasında `KAMERA_KAYNAK` (`usb:0`, `http://192.168.1.30:8081/video`, `dosya:C:/video/deneme.mp4`).

Sürekli kayıt izleme yalnız Luxriot kameralarında vardır. Tüm ayarların açıklaması [.env.ornek](.env.ornek) dosyasındadır.
`.env` değişince sistemi yeniden başlatın: `powershell -ExecutionPolicy Bypass -File baslat.ps1`

## İlk kullanım

1. **Çizgiyi çizin:** Canlı sayfasında, insanların kameraya yürürken geçtiği yere. Yalnız kameraya doğru geçiş sayılır.
2. **Kişi ekleyin:** Kişi çizgiden birkaç kez geçsin. Kişiler sayfasında tanınmayan geçişlerini seçip adını yazın.
3. **İşaretleyin:** İlk günlerde geçişleri doğru/yanlış olarak işaretleyin; örnek arttıkça tanıma güçlenir.
   Kişi başına 10–20 geçiş iyi bir başlangıçtır.

## Kapı bağlama (isteğe bağlı)

`.env` dosyasında:

```ini
KAPI_SISTEMI=http
KAPI_ADI=Ana kapı
KAPI_HTTP_URL=http://192.168.1.50/relay/0?turn=on
```

Rölenin ne kadar çekili kalacağını (ör. 1 sn) rölenin kendi ayarından verin. Sistem **Deneme** modunda başlar: kararlar
kaydedilir, kapı açılmaz. Kişilere Yetkiler sayfasından izin verin, kapının başında deneyin, sonra Canlı sayfasından
**Aktif** yapın. Diğer kapılar (HTTP rölesi ya da ZKTeco) Cihazlar sayfasından eklenir.

Kapının otomatik açılması için: kişi yeterince emin tanınmalı, o kapıya yetkisi olmalı, saat uygun olmalı ve son
komuttan 5 sn geçmiş olmalı. Ayar dosyası bozuksa ya da görüntü 2 sn'den eskiyse kapı açılmaz.

> **Uyarı:** Canlılık denetimi yoktur; fotoğraf ya da ekrandaki bir yüz sistemi yanıltabilir. Yüksek güvenlik gereken
> kapıda tek başına kullanmayın, kart ya da şifreyle birlikte kullanın. Acil çıkış hiçbir zaman bu sisteme bağlı olmamalı.

## Başka bilgisayara taşıma

Tüm kişiler, geçişler, ayarlar ve kullanıcı hesaplarıyla tek klasör hazırlanır; hedefte Python ya da internet gerekmez.

1. Eski bilgisayarda FaceID klasöründe çalıştırın (eskisini kapatır, yanında `FaceID_KURULUM` klasörünü oluşturur):

   ```powershell
   powershell -ExecutionPolicy Bypass -File tasima_paketi.ps1 -EskiyiKapat
   ```
2. Klasörün tamamını yeni bilgisayara (Windows 10/11 ya da Server) kopyalayıp **KURULUM** dosyasına çift tıklayın.
   `C:\FaceID` klasörüne kurulur ve bilgisayar açılınca, oturum açılmasa da başlar.
3. Çalıştığını görünce `FaceID_KURULUM` klasörünü iki bilgisayardan da silin: yüz verisi ve cihaz şifrelerini açık yazıyla içerir.

## Güvenlik ve kişisel veri

- Yüz verisi biyometrik veridir. Kullanmadan önce kişileri bilgilendirin ve açık rızalarını alın (KVKK / GDPR).
- `.env`, `data/` ve `guvenlik/` klasörleri şifre ve yüz verisi içerir; `.gitignore` bunları depo dışında tutar. Paylaşmayın.
- Arayüz yalnız kurulu bilgisayardan açılır. Ağdan açmak için HTTPS sertifikası zorunludur (`.env`, 5. bölüm) ya da
  [IIS kurulumu](IIS_KURULUM.md) kullanılabilir.
- Kayıtlar en çok 30 gün tutulur, süresi dolan kendiliğinden silinir.

## Sık işlemler

| İş | Komut |
|---|---|
| Başlat / yeniden başlat | `powershell -ExecutionPolicy Bypass -File baslat.ps1` |
| Ayarları ve kamerayı denetle | `.venv\Scripts\python.exe kontrol.py --ag` |
| Yönetici şifresini sıfırla | `.venv\Scripts\python.exe yonetici.py sifre <ad>` |
| Başka bilgisayara veriyle taşı | `powershell -ExecutionPolicy Bypass -File paketle.ps1` |
| Kapı kurallarını test et | `.venv\Scripts\python.exe testler\test_kapi.py` |
| Otomatik başlatmayı kaldır | `Unregister-ScheduledTask -TaskName 'FaceID Bekci'` |

Sorun olursa `data\log\galeri_hata.log` ve `data\log\canli_<gün>.log` dosyalarına bakın. Zayıf bilgisayarda `.env` içinde
`FACEID_IMZA_ISCI=1` yapın ve `FACEID_ILGI_BOLGE` ile aranan alanı daraltın.

## Modeller

Depoda yer almaz; `modelleri_indir.py` resmî kaynaklarından indirir ve SHA-256 ile doğrular.

| Model | Görev | Lisans |
|---|---|---|
| [AuraFace v1](https://huggingface.co/fal/AuraFace-v1) | yüz imzası | Apache-2.0 |
| [YuNet](https://github.com/opencv/opencv_zoo/tree/main/models/face_detection_yunet) | yüz bulma | MIT |
| [YOLOX-S](https://github.com/opencv/opencv_zoo/tree/main/models/object_detection_yolox) | kişi bulma | Apache-2.0 |
