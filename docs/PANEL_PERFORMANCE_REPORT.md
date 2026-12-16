# V2.0.027 performans raporu

Ölçüm yerel Cloud Linux, Python 3.12, Chromium 156.0.8078.79 ve geçici boş SQLite defteri ile yapıldı. Canlı sağlayıcılar ve opsiyonel ML kütüphaneleri devrede değildi. Ölçümler Windows Server 2022 donanımı ve üretim yükü için genellenemez.

| Ölçüm | Taban | V2.0.027 |
|---|---:|---:|
| Vite giriş JS | 298,96 kB | 240,55 kB |
| Vite giriş JS gzip | 87,59 kB | 75,46 kB |
| Loopback `GET /api/health` medyanı | — | 3,74 ms (7 tekil istek, 3,10–16,86 ms) |
| Backend process `VmRSS` | — | 53.932 KiB (52,7 MiB) |
| Backend process `VmHWM` | — | 53.932 KiB (52,7 MiB) |
| Rota ve genişlik kombinasyonu | — | 161 Chromium kontrolü |

Giriş JS tüm rotaların toplam indirme boyutunu yansıtmaz. Vite, özellik ekranlarını dinamik paketlere ayırır. Piyasa araması sayfa başına en çok 50 sonuç döndürür. Tarihsel tarama 16 sembol ve seri başına 65 kapanmış mum ile sınırlıdır. Yeni Paper dolum sayfasında limit 100 satırı aşmaz. Görünmeyen sekmelerde polling mevcut `useApi` davranışıyla bekletilir. Yeni bir arka plan worker’ı yoktur.

Üretim RAM’i, aktif eğitim ve arşiv indirme yükünde gecikme, milyon satırlı gerçek V131 sorguları, mobil FPS ve uzun süreli eşzamanlı yük **NOT_RUN**. Ham ölçümler teslimattaki `browser-results.json` dosyasındadır.
