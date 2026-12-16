# ALODBE 2.0 — V2.0.025 Windows kurulum ve güncelleme rehberi

Bu paket **yalnızca Paper (sanal) işlem** yapar. Gerçek emir gönderme özelliği yoktur ve
açılamaz. Paket API anahtarı, giriş anahtarı veya başka bir gizli bilgi içermez.

* Hedef: Windows Server 2022, Python 3.12, kurulum dizini `C:\ALODBE-2.0`.
* Tek port: `8710` (yalnız `127.0.0.1`). Yeni dış port açılmaz; Tailscale erişimi
  olduğu gibi kalır.
* Paket adı: `ALODBE-2.0-V2.0.025-Windows.zip` (GitHub Actions artefaktı
  `alodbe-windows-tested-package` içinde, yanında `.sha256`, `.commit` ve test günlüğü).

## 1. Paketi doğrula

Artefakt ZIP'ini indirip açın. İçteki paketin SHA-256 değeri `.sha256` dosyasındakiyle
aynı olmalıdır; değilse **kurmayın**:

```powershell
$pkg = 'C:\Staging\ALODBE-2.0-V2.0.025-Windows.zip'
(Get-FileHash -LiteralPath $pkg -Algorithm SHA256).Hash.ToLowerInvariant()
Get-Content 'C:\Staging\ALODBE-2.0-V2.0.025-Windows.sha256'
```

Paketi **`C:\ALODBE-2.0` dışında** bir klasöre açın (ör. `C:\Staging\v2025`).
Kurulum betiği her dosyanın SHA-256 değerini `release-manifest.json` ile karşılaştırır;
bu bütünlük kontrolü kapatılamaz.

## 2. Mevcut kurulumu güncelle (veri silinmez)

Kurulu VPS sürümü `fc808d04…` (V2.0.014) veya sonrası ise yerinde güncelleme yapılır.
Sıfırdan kurulum **yapılmaz**. Önce arka ucu durdurun:

```powershell
& 'C:\ALODBE-2.0\scripts\stop_windows.ps1'
```

(Eski sürümde `stop_windows.ps1` yoksa çalışan pencerede Ctrl+C.)

Güncelleme sırasıyla şunları yapar ve herhangi bir adım başarısız olursa **otomatik
geri döner** (`ROLLBACK_COMPLETE`):

1. Paket ve kurulu sürümün dosya karmalarını doğrular; bağımlılık kilidi değiştiyse
   durur (`UPDATE_DEPENDENCY_LOCK_CHANGED`).
2. `C:\ALODBE-2.0\backups\<zaman>-<eski commit>` altına kodu, makbuzu, operatör
   ayarını ve veritabanını (SQLite yedekleme API'si, bütünlük kontrollü) yedekler.
3. Kodu değiştirir, migration'ı çalıştırır (şema 13: replay tabloları, Academy V2
   alanları), Paper defteri ve V131 geçmişinin değişmediğini doğrular.
4. Operatör ayarını v4'e yükseltir; V2.0.025 kaynakları (Binance WebSocket akışı,
   GeckoTerminal) **kapalı** kalır, ayrıca onay gerekir.

Tek parça komut (paket `C:\Staging\v2025` altına açılmış olmalı):

```powershell
$ErrorActionPreference='Stop'; $s='C:\Staging\v2025'; $c=(Get-Content "$s\..\ALODBE-2.0-V2.0.025-Windows.commit" -Raw).Trim(); $i=(Get-Content 'C:\ALODBE-2.0\install-receipt.json' -Raw|ConvertFrom-Json).commit; & "$s\scripts\update_windows.ps1" -Commit $c -InstalledCommit $i; & 'C:\ALODBE-2.0\scripts\verify_windows.ps1'
```

Başarılı çıktı `UPDATE_PASS` ve ardından `VERIFY_PASS` içerir. Sonra başlatın:

```powershell
& 'C:\ALODBE-2.0\scripts\start_windows.ps1'
```

## 3. Yeni kaynakları isteğe bağlı aç

Her kaynak ayrı onaydır; bir onay diğerini kapsamaz (arka uç durmuşken):

```powershell
& 'C:\ALODBE-2.0\scripts\configure_windows.ps1' -ApproveBinanceObservations -ApproveBinanceStream -AutoPaperUniverse 'binance_futures=BTCUSDT,ETHUSDT'
```

* `-ApproveBinanceStream`: herkese açık `wss://fstream.binance.com` bookTicker akışı.
  REST onayı (`-ApproveBinanceObservations`) olmadan kabul edilmez. Kopuşta fiyatlar
  geçersiz sayılır, REST yedeğine düşülür; 418/429'da en az 10 dk (veya Retry-After)
  beklenir.
* `-ApproveBealodGecko`: GeckoTerminal trending/new pools keşfi. Dinamik izleme listesi
  (`-BealodDynamicWatchlist`) olmadan kabul edilmez; DEX Screener yedek kaynak kalır.

Configure, mevcut tüm seçimleri yeniden yazar; açık tutmak istediğiniz diğer onayları da
aynı komutta verin.

## 4. Sağlık kontrolü, yedek, geri alma

```powershell
& 'C:\ALODBE-2.0\scripts\verify_windows.ps1'     # salt okunur sağlık kontrolü (VERIFY_PASS)
& 'C:\ALODBE-2.0\scripts\backup_windows.ps1'     # elle yedek (arka uç durmuş olmalı)
```

Önceki sürüme dönüş (arka uç durmuş olmalı). Yedek adı `C:\ALODBE-2.0\backups`
altındaki klasör adıdır; güncellemenin yazdığı ad `install-receipt.json` içindeki
`update_backup` alanındadır:

```powershell
$b=Split-Path -Leaf ((Get-Content 'C:\ALODBE-2.0\install-receipt.json' -Raw|ConvertFrom-Json).update_backup); & 'C:\ALODBE-2.0\scripts\stop_windows.ps1'; & 'C:\ALODBE-2.0\scripts\rollback_windows.ps1' -Backup $b -RestoreDatabase
```

Geri alma önce mevcut durumun tam bir güvenlik yedeğini alır (`…-pre-rollback-…`);
hiçbir veri silinmez. Güncellemeden sonra yapılan Paper işlemleri bu güvenlik
yedeğinde kalır. `-RestoreDatabase` verilmezse ve veritabanı eski sürümden yeniyse
geri alma reddedilir (`ROLLBACK_REQUIRES_DATABASE_RESTORE_FLAG`).

## 5. Bilinen sınırlar

* Hisse piyasaları (BIST, NASDAQ, NYSE, XETRA) için **canlı paper**, izinli ve zaman
  damgalı bid/ask akışı olmadan `BLOCKED` kalır; geçmiş veri canlı fiyat yerine
  kullanılmaz. Replay/Backtest sayfası geçmiş veriyle araştırma yapar; sonuçları canlı
  performans sayılmaz.
* XGBoost ve FreqAI entegre değildir (panelde "entegre değil" olarak görünür).
* Gerçek bağlantı testleri (Binance, GeckoTerminal, DEX Screener, Jupiter) CI'da
  çalıştırılmaz; kurulumdan sonra operatör kabul adımıdır.
