# V2.0.027 panel test raporu

| Kontrol | Durum | Sonuç |
|---|---|---|
| Zorunlu test komutu | VERIFIED | `./scripts/test_all.sh`. Ruff lint ve format, Python 3.12, TypeScript, Vitest ve Vite üretim derlemesi geçti. |
| Backend fixture | VERIFIED | 395 geçti, 9 opsiyonel ML veya simülasyon bağımlılığı koşulmadı. Yeni testlerde V131 arama ve sayfalama, arşiv baytlarının korunması, piyasa/para birimi ayrımı, grafik zamanı, tarihsel radar, korelasyon ve gecikme, DCF/Reverse DCF, Paper dolum sayfası ve yetki denetimi var. |
| Frontend fixture | VERIFIED | 14 Vitest testi geçti. Giriş, token belleği, hata/boş görünüm, navigasyon, veri kalitesi, araştırma, Academy ve replay dahil. |
| Çalışan derleme + Chromium | VERIFIED | 23 rota × 7 genişlik. 360, 390, 430, 768, 1024, 1440, 1920 px. Piyasa ayrımı, salt okunur Auto Paper, komut paleti, hash rota, yatay taşma ve konsol hatası kontrolü. Geçici gerçek API/SQLite kullanıldı. |
| PWA | VERIFIED | Chromium çevrimdışı kabuk yeniden yükleme, offline uyarısı, API’nin cache dışında olması, sembol rotası yeniden açma. |
| Üretim veri sağlayıcıları | NOT_RUN | İzinli VPS akışları, ETRE, gerçek V131, devam eden download/feature generation ve canlı fiyatlar yok. HTML ekran görüntüleri boş test defterini gösterir. |
| Fiziksel mobil tarayıcılar | NOT_RUN | iPhone Safari, Android Chrome ve Windows Edge fiziksel/cihaz testi yok. Chromium dokunmatik ve viewport emülasyonu kullanıldı. |
| Windows | PARTIAL | Windows ZIP mevcut commit tabanlı paketleyici ile üretilir. Dosya manifesti, SHA-256 ve paket yapısı Linux’ta doğrulanabilir. Gerçek Windows Server 2022 update ve rollback çalıştırılmadı. |
| Opsiyonel bağımlılıklar | NOT_RUN | LightGBM, River, Qlib, Torch/PPO, VectorBT ve NautilusTrader için kurulu olmayan ek kütüphane testleri. Ağır model veya worker devreye alınmadı. |

## Komutlar

```bash
./scripts/test_all.sh
python scripts/test_terminal_browser.py --output /tmp/alodbe-browser-evidence
```

Tarayıcı komutu üretim derlemesi ve geliştirme Python ortamına ek olarak çalıştıran Python ortamında Playwright ve Chromium ister. Test kendi geçici veritabanı ve tek kullanımlık token ile loopback 8710 portunu kullanır. Ortamdan üretim operatör yapılandırmasını almaz.
