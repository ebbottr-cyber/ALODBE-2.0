# Windows Server 2022 güncelleme ve geri alma

V2.0.027 commit doğrulamalı ZIP paketini Windows’a aktarın ve kurulu dizinden ayrı bir dizine açın. Paket SHA-256 ve `release-manifest.json` içindeki 64 karakterlik sürüm commit’ini kabul raporuyla eşleştirin. Mevcut kurulumun commit’ini kurulum makbuzundan alın.

Mevcut Windows güncelleme mekanizması backend’i operatörün uygun bakım penceresinde durdurmasını gerektirir. İndirme veya feature generation devam ediyorsa güncellemeyi o süreci etkilemeyecek bir pencereye bırakın. Bu çalışma sunucuda hiçbir komut çalıştırmadı.

```powershell
$Root = 'C:\ALODBE-2.0'
$Package = 'C:\ALODBE-updates\ALODBE-V2.0.027'
$Release = Get-Content -Raw (Join-Path $Package 'release-manifest.json') | ConvertFrom-Json
$InstalledCommit = '<kurulum-makbuzundaki-64-karakterli-commit>'

# Mevcut yetkili operatör ve planlı bakım penceresi gerektirir.
& "$Root\scripts\stop_windows.ps1" -InstallRoot $Root
& "$Root\scripts\backup_windows.ps1" -InstallRoot $Root
& "$Package\scripts\update_windows.ps1" -InstallRoot $Root -Commit $Release.commit -InstalledCommit $InstalledCommit
# start_windows.ps1 ön planda çalışır. verify komutunu ikinci PowerShell'de çalıştırın.
& "$Root\scripts\start_windows.ps1"
& "$Root\scripts\verify_windows.ps1"
```

`backup_windows.ps1` mevcut kodu, makbuzu, operatör yapılandırmasını ve SQLite yedeğini alır. V131 ve DPAPI sırları mevcut yerde kalır. Başarılı güncellemenin çıktısındaki update yedek kimliğini saklayın. Varsayılan rollback güncel defteri korur, önceki kod ve kurulum makbuzunu döndürür.

```powershell
& "$Root\scripts\stop_windows.ps1" -InstallRoot $Root
& "$Root\scripts\rollback_windows.ps1" -InstallRoot $Root -Backup '<güncelleme-yedek-kimliği>'
# start_windows.ps1 ön planda çalışır. verify komutunu ikinci PowerShell'de çalıştırın.
& "$Root\scripts\start_windows.ps1"
& "$Root\scripts\verify_windows.ps1"
```

Sadece kod rollback’i bu aday için yeterlidir çünkü SQLite şeması değişmedi. `-RestoreDatabase` ayrı bir operatör kararıdır ve yedek sonrasındaki paper kayıtlarını etkin veritabanından kaldırır. Önceki ve sonraki yedeğin konumunu kaydedin. Windows Server 2022 üzerinde install/update/restart/rollback kabulü bu Cloud makinesinde çalıştırılmadı.
