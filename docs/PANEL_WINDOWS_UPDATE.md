# Windows Server 2022 güncelleme ve geri alma

V2.0.027 commit doğrulamalı ZIP paketini Windows’a aktarın ve kurulu dizinden ayrı bir dizine açın. Paket SHA-256 ve `release-manifest.json` içindeki 64 karakterlik sürüm commit’ini kabul raporuyla eşleştirin. Mevcut kurulumun commit’ini kurulum makbuzundan alın.

Mevcut Windows güncelleme mekanizması backend’i operatörün uygun bakım penceresinde durdurmasını gerektirir. İndirme veya feature generation devam ediyorsa güncellemeyi o süreci etkilemeyecek bir pencereye bırakın. Bu çalışma sunucuda hiçbir komut çalıştırmadı.

```powershell
$Root = 'C:\ALODBE-2.0'
$Package = 'C:\ALODBE-updates\ALODBE-V2.0.027'
$Release = Get-Content -Raw (Join-Path $Package 'release-manifest.json') | ConvertFrom-Json
$InstalledCommit = '<kurulum-makbuzundaki-64-karakterli-commit>'

# Gerekirse, eski sürümü kurduğunuz operatör oturumunda durdurun.
& "$Package\scripts\stop_windows.ps1" -InstallRoot $Root
if (Test-Path -LiteralPath "$Root\scripts\backup_windows.ps1") {
    & "$Root\scripts\backup_windows.ps1" -InstallRoot $Root
}
& "$Package\scripts\update_windows.ps1" -InstallRoot $Root -Commit $Release.commit -InstalledCommit $InstalledCommit
# start_windows.ps1 ön planda çalışır. verify komutunu ikinci PowerShell'de çalıştırın.
& "$Root\scripts\start_windows.ps1"
& "$Root\scripts\verify_windows.ps1"
```

Güncelleme kod, makbuz, operatör yapılandırması ve SQLite için doğrulanmış bir yedek alır. Kurulu sürüm destekliyorsa `backup_windows.ps1` ayrıca bağımsız bir ön yedek alır. V131 ve DPAPI sırları mevcut yerde kalır. Başarılı güncellemenin çıktısındaki update yedek kimliğini saklayın. Varsayılan rollback güncel defteri korur, önceki kod ve kurulum makbuzunu döndürür.

```powershell
& "$Root\scripts\stop_windows.ps1" -InstallRoot $Root
& "$Root\scripts\rollback_windows.ps1" -InstallRoot $Root -Backup '<güncelleme-yedek-kimliği>'
# start_windows.ps1 ön planda çalışır. verify komutunu ikinci PowerShell'de çalıştırın.
& "$Root\scripts\start_windows.ps1"
& "$Root\scripts\verify_windows.ps1"
```

V2.0.025 Market Data Recovery ile V2.0.027 SQLite şema sürümü aynıdır. Daha eski bir sürümden geldiyseniz ve güncelleme şemayı yükselttiyse varsayılan rollback işlemi güvenli şekilde reddedilir. `-RestoreDatabase` ayrı bir operatör kararıdır. Bu bayrakla yedek sonrasındaki Paper kayıtları etkin veritabanından çıkar ve rollback öncesi güvenlik yedeğinde saklanır. İki yedeğin de konumunu kaydedin. Bu Cloud makinesi Windows Server 2022 değildir. GitHub Actions sonucu için teslim kabul raporuna bakın.

## V2.0.028

V2.0.028 veritabanı şeması 16’dır. Güncelleme kod ve veritabanı yedeği, SHA-256 manifest doğrulaması, boş disk ve RAM denetimi, değişmeyen bağımlılık kilitlerinin doğrulanması, veri taşıma ve 8710 üzerinde yerel sağlık testi içerir. ZIP’in içindeki PWA, paketlenen commit’ten derlenir. Windows uygulaması bakım penceresinde durdurulur. Güncelleme bir servis veya zamanlanmış görev kurmaz.

Dağıtım dosyaları aynı dizindeyken, ZIP’in SHA-256 değerini ve hedef commit’i teslim kaydıyla eşleştirin. `InstalledCommit` kurulum makbuzundaki 64 karakterlik değerdir.

```powershell
& .\apply_windows_package.ps1 -Package .\ALODBE-2.0-V2.0.028-Windows.zip -PackageSha256 '<doğrulanmış-zip-sha256>' -Commit '<teslimdeki-commit>' -InstalledCommit '<kurulum-makbuzundaki-commit>' -InstallRoot 'C:\ALODBE-2.0'
```

Windows yapılandırıcısı `-ApproveEquitySync`, `-DelayedEquityFeeds` ve `-ApproveBealodDex` seçeneklerini de saklayabilir. Bu seçenekler güncellemede kendiliğinden açılmaz. `-ApproveEquitySync` işletim dizinindeki `var\equity-sync.json` dosyasını kullanır. Kaynak sözleşmeleri ve izin kanıtları için [hisse güncelleme](EQUITY_SYNC.md), [gecikmeli Paper](DELAYED_EQUITY.md) ve [BEALOD](BEALOD_EXECUTION.md) belgelerine bakın.

Başarı sonrası güncelleme öncesi sürüme dönüş şema farkı nedeniyle veritabanı yedeğini geri yüklemeyi gerektirir. Bu işlem güncelleme sonrasındaki hareketleri aktif defterden çıkarır. Geri alma başlamadan hemen önce alınan ayrı güvenlik yedeğinde bu hareketler korunur.

```powershell
& 'C:\ALODBE-2.0\scripts\rollback_windows.ps1' -InstallRoot 'C:\ALODBE-2.0' -Backup '<UPDATE_BACKUP-dizin-adı>' -RestoreDatabase
```
