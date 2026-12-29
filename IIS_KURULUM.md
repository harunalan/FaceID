# FaceID'yi Windows Server'da IIS ile çalıştırma

Hazır klasör (`FaceID_IIS`) kendi kendine yeterlidir: Python, paketler, modeller, kişiler, yetkiler ve kullanıcı hesapları
içindedir. FaceID'nin kurulu olduğu bilgisayarda [`paketle.ps1`](paketle.ps1) ile oluşturulur. Sunucuda Python kurmak ya da internete çıkmak gerekmez. Windows Server 2019 veya üstü (64 bit) önerilir.

## Kurulum

1. **Kopyala:** `FaceID_IIS` klasörünü sunucuya kopyalayın, ör. `C:\inetpub\FaceID`. Kullanıcı klasörü (Masaüstü, Belgeler)
   ya da ağ klasörü olmasın.
2. **New site:** IIS Manager → Sites → *Add Website*

   | Alan | Değer |
   |---|---|
   | Site name | `faceid.example.com` |
   | Physical path | kopyaladığınız klasör |
   | Binding | `https`, port `443` |
   | Host name | `faceid.example.com` |
   | SSL certificate | bu adı kapsayan şirket sertifikası (ör. `*.example.com`) |

3. **`KURULUM.cmd`** dosyasına çift tıklayın ve yönetici onayını verin. Yalnız bir kez gerekir. "KURULUM BITTI" yazınca site hazırdır.

IIS sunucuda hiç yoksa önce `KURULUM.cmd` çalıştırın: IIS'i kurar, 2. adımı yapmanızı bekler ve kendisi devam eder.

**Neden bir kez KURULUM.cmd?** IIS, Python programı çalıştırmayı kendiliğinden bilmez; bunun için gereken Microsoft eklentisi,
Windows bileşeni ve klasör izinleri sunucunun kendisine kurulur, klasörle birlikte kopyalanamaz.

## Kurulumdan sonra

1. **Eski bilgisayardaki FaceID'yi kapatın.** İkisi birlikte çalışırsa kapı iki kez açılır.
2. `https://faceid.example.com/` adresini açın; bugünkü kullanıcı adı ve şifrenizle girin.
3. **Cihazlar** sayfasından kamera ve (varsa) Luxriot bilgilerini bir kez yazın; eklenen kapıları silip yeniden ekleyin.
   Ana kapı kullanılıyorsa `KAPI_*` satırlarını sunucudaki klasörde `.env` dosyasına yazın ve havuzu *Recycle* edin.
   Cihaz şifreleri Windows korumasıyla yalnız kaydedildiği bilgisayarda çözülür, bu yüzden taşınmaz.
4. Kapı modu **DENEME** başlar. Görüntüyü görüp deneme yaptıktan sonra Aktif'e geçin.

Ağ tarafında gerekenler: `faceid.example.com` adının DNS'te sunucuyu göstermesi; sunucunun kameralara, kapı cihazlarına ve
(varsa) Luxriot'a ulaşabilmesi.

## KURULUM.cmd ne yapar

| Adım | Ayrıntı |
|---|---|
| IIS özellikleri | Web Server, Application Initialization, Request Filtering (yoksa kurar) |
| Media Foundation | Görüntü kitaplığı bunsuz açılmaz (yoksa kurar; sunucuyu yeniden başlatmak gerekirse söyler) |
| HttpPlatformHandler | `kurulum_dosyalari` içindeki Microsoft paketi; imzası doğrulanır |
| https | Sitede https yoksa ve sunucuda bu ada uygun sertifika varsa bağlamayı ekler |
| Uygulama havuzu | Hep açık, boşta kapanmaz, zamanlı yeniden başlama yok, iki kopya üst üste binmez. Havuz ortaksa FaceID'ye özel havuz açar |
| İzinler | Havuzun hesabına klasörü okuma, yalnız `data` ve `guvenlik` klasörlerine yazma |
| Doğrulama | Siteyi başlatır ve yanıt verene kadar bekler |

Tekrar çalıştırmak zararsızdır. Çıktısı: `data\log\iis_kurulum.log`.

## Sorun olursa

- **Giriş yapılamıyor, "https" uyarısı:** sitede https bağlaması ve sertifika olmalı; şifreler ağda açık gitmesin diye http ile giriş kapalıdır.
- **500.19 / 502 hatası:** `KURULUM.cmd` çalıştırılmamış ya da yarım kalmıştır; yeniden çalıştırın.
- **"Bu adres kabul edilmiyor":** sitenin Host name alanı farklıdır; düzeltip `KURULUM.cmd` çalıştırın.
- **Ayrıntı:** `data\log\iis_*.log`, `data\log\canli_<gün>.log`, Olay Görüntüleyicisi → Uygulama (HttpPlatformHandler).

## Günlük kullanım

- **Yeniden başlatma:** IIS Manager → Application Pools → sitenin havuzu → *Recycle*.
- **Güncelleme:** değişen program dosyalarını kopyalayın (`data` ve `guvenlik` klasörlerinin üzerine yazmayın), havuzu *Recycle* edin.
- **Şifre unutulursa (sunucuda):** `python\python.exe yonetici.py sifre <ad>`
- IIS'in kendi erişim günlükleri (`C:\inetpub\logs\LogFiles`) FaceID'nin 30 günlük temizliğine dahil değildir.

## Hazır klasörü yeniden oluşturma

Eski bilgisayarda, FaceID klasöründe: `powershell -ExecutionPolicy Bypass -File paketle.ps1`
(geçiş videoları da gelsin istenirse sonuna `-Videolu`). Taşımadan hemen önce çalıştırın ki son kayıtlar da gelsin.
