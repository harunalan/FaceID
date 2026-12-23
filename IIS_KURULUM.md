# FaceID'yi Windows Server IIS altında çalıştırma

IIS, FaceID'yi (Python) **HttpPlatformHandler** ile kendisi başlatır, çökerse yeniden başlatır ve sunucu açılınca
(kimse oturum açmasa da) çalıştırır. Alan adı ve HTTPS sertifikası IIS sitesindedir; FaceID yalnızca IIS'in
ilettiği istekleri sunucunun içinde (127.0.0.1) dinler. Kamera izleme ve otomatik kapı, sayfa açık olmasa da çalışır.

## Kurulum (bir kez)

1. **Klasörü kopyalayın**: bu depoyu sunucuya indirin, ör. `C:\inetpub\FaceID`.
   Kullanıcı klasörü (Masaüstü, Belgeler) yerine böyle bir yol önerilir.
2. **Python 3.11** kurulu olmalı: python.org → Windows installer → **"Install for all users"** işaretli.
3. **IIS Manager → Sites → Add Website**
   - *Site name*: ör. `FaceID`
   - *Physical path*: kopyaladığınız klasör (`C:\inetpub\FaceID`)
   - *Binding*: `https`, port `443`, *Host name*: `faceid.example.com`, *SSL certificate*: alan adının sertifikası
     (https önerilir; `http` / 80 de çalışır ama şifre ve oturum ağda açık gider)
4. Klasördeki **`iis_kurulum.ps1`** dosyasına sağ tık → **PowerShell ile çalıştır** (yönetici onayı ister).
   - `.env` yoksa oluşturur ve durur: `.env` dosyasını doldurun (kamera adresi, kapı) ve betiği tekrar çalıştırın.
5. İlk yönetici (bir kez, sunucuda, klasörde açılan PowerShell'de):
   ```
   .venv\Scripts\python.exe yonetici.py ekle <ad>
   ```
   Tarayıcıda `https://faceid.example.com/` → bu kullanıcıyla giriş.

## iis_kurulum.ps1 ne yapar

| Adım | Ayrıntı |
|---|---|
| IIS özellikleri | Web Server, Application Initialization, Request Filtering (yoksa kurar) |
| HttpPlatformHandler | Microsoft'tan indirir (internetsiz sunucuda `kurulum_dosyalari\httpPlatformHandler_amd64.msi` olarak koyun); Microsoft imzası doğrulanır |
| Python ortamı | `.venv` + paketler (`requirements.txt`) ve modeller. Başka bilgisayardan kopyalanmış `.venv` yeniden kurulur |
| .env | Sitenin alan adını (Bindings → Host name) `FACEID_ADRES`'e yazar; `kontrol.py --ag` ile kamera bağlantısını doğrular |
| Uygulama havuzu | No Managed Code, **AlwaysRunning**, boşta kapanma **yok** (Idle Timeout 0), zamanlı geri dönüşüm **yok**, eski/yeni süreç **üst üste binmez**, Preload açık. Havuz başka sitelerle ortaksa FaceID'ye özel havuz açar |
| İzinler | Havuz kimliğine (`IIS AppPool\<havuz>`): klasör okuma, `data` ve `guvenlik` yazma, Python klasörü okuma |
| Eski yöntem | Bu klasöre ait "FaceID Bekci" görevini kapatır, `baslat.ps1` ile açılmış kopyayı durdurur |
| Doğrulama | Havuzu yeniden başlatır, `/api/saglik` yanıt verene kadar bekler (ilk açılış 1-2 dk) |

Betik tekrar çalıştırılabilir (ayarları yeniden uygular). Çıktısı: `data\log\iis_kurulum.log`.

## Günlük kullanım

- **Yeniden başlatma**: IIS Manager → Application Pools → FaceID havuzu → *Recycle*.
  `baslat.ps1` IIS kurulumunda çalışmaz (ikinci kopya kapıyı iki kez açardı); FaceID aynı klasörde ikinci kopyanın
  başlamasına zaten izin vermez (`data\calisiyor.kilit`).
- **Güncelleme**: yeni dosyaları kopyalayın, havuzu *Recycle* edin. `requirements.txt` değiştiyse `iis_kurulum.ps1`'i tekrar çalıştırın.
- **Alan adı değişti / yeni binding**: `iis_kurulum.ps1`'i tekrar çalıştırın (`FACEID_ADRES` güncellenir).
- **Hata ayrıntısı**: `data\log\iis_*.log` (Python çıktısı), `data\log\canli_<gün>.log`, Olay Görüntüleyicisi → Windows Günlükleri → Uygulama (kaynak: HttpPlatformHandler).
- **FaceID kısayolu** (`ac.ps1`) IIS kurulumunda sitenin adresini açar.

## Notlar

- `web.config` tüm istekleri FaceID'ye yönlendirir; IIS klasördeki hiçbir dosyayı (`.env`, `data`, `models`, `guvenlik`)
  doğrudan sunmaz. Erişim yine yönetici girişiyle korunur (Host ve kaynak kontrolü, CSRF, oturum).
- Gerçek istemci IP'si (giriş kilidi ve oturum bağlama için) IIS'in eklediği `X-Forwarded-For`'dan alınır.
- IIS'in kendi erişim günlükleri (`C:\inetpub\logs\LogFiles`) FaceID'nin 30 günlük temizliğine dahil değildir;
  IIS'te günlük saklama/silme ayarını kurum politikasına göre yapın.
- IIS kurulumunda `.env`'deki `FACEID_PORT`, `FACEID_DINLE`, `FACEID_TLS_*` kullanılmaz (port ve HTTPS IIS'tedir).
