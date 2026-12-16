# Veri kaynakları ve güncellik

| Kaynak | Kapsam | Kabul durumu |
|---|---|---|
| V131 snapshot + türetilmiş katalog | Geçmiş mumlar, bar zamanları, kimlik ve kapsam | Yerel fixture doğrulandı. Gerçek VPS arşivi ve indeks ilerlemesi bu Cloud ortamında erişilebilir değil. |
| Yerel CSV ve izinli equity güncellemeleri | Geçmiş grafik/SMA/replay; piyasa bazlı adaptör | Kaynak dosyası kuruluysa çalışır. Yeni harici provider yok. |
| Paper SQLite | Defter ve risk limitleri | Mahrem veri. Yerel geçici defter ve kaynak kodu test edildi. |
| Binance USDM | Onaylı read-only bookTicker WebSocket/REST | Fixture desteği var. Üretim izinleri, kotasyon tazeliği ve ETRE worker bu çalışmada doğrulanmadı. |
| Solana, DEX Screener, GeckoTerminal, Jupiter | Onaylı mevcut sağlayıcılardan havuz gözlemi, keşif ve boyutlu round-trip quote | Uygulama içi ayrı onay gerekir. Üretim feed’i kullanılmadı. Holder yoğunluğu ve likidite kilidi UNKNOWN. |
| Yerel haber snapshot | Yapılandırılmış HTTPS bağlantısı, yayıncı, haber yayın zamanı ve snapshot güncellemesi | Yerel kaynak yoksa UNAVAILABLE. Snapshot zamanı ayrı, satır bazında ingest alanı henüz yok. |
| Opsiyonel AI araştırma kütüphaneleri | Metrikler, registry, eğitim sonuçları ve artifact | Kurulu ve hazır adaptörler mevcut registry’den gelir. Ağır ML indirilmedi. |
| Operatör varsayımları | DCF, Reverse DCF, duyarlılık | Hesap örnekleri doğrulandı. Şirket finansalı veya piyasa fiyatı olarak kullanılmaz. |

Teyit edilmiş makro seriler, KAP, bilanço/temettü, endeks ticker, gerçek zamanlı FX ve kalibre OOS konsensüs kanıtı bu adayda yok. Veri kaynağı sağlığı, bir sembolün canlı ve işlem yapılabilir olduğunu kanıtlamaz.

## Resmî duyuru akışı ve operatör strateji kayıtları

Haber Merkezi TCMB yıllık duyuru listesi, ECB basın RSS’i, SEC basın RSS’i ve BEA RSS’inden başlık, bağlantı ve yayın bilgisini okur. İlk talepte getirir ve sonucu kaynak başına iki dakika RAM’de saklar. Kaynak geçici olarak erişilemezse son başarılı okuma 24 saate kadar işaretli olarak gösterilir. TCMB duyuru listesi saat sağlamadığından yayın günü gösterilir. Son 24 saat filtresi yalnızca yayın saati olan kayıtları içerir.

Önceden kullanılan haber stratejisinin çıktıları operatörün mevcut izinli `news-snapshot.json` akışına yazılıyorsa ilgili haber satırı isteğe bağlı `strategy_impact` nesnesi taşıyabilir. Alanlar `strategy_id`, `market_id`, `summary` ve saat dilimli `evaluated_at` değerleridir. Yayın ve snapshot zamanı arasındaki kayıtlar gösterilir. Uygulama kayıttaki yorumu etiketler ve işlem sinyali üretmez.

Grafik açılışı her piyasanın kendi V131 kataloğu, izinli yerel equity aktarımı, piyasa CSV dosyası veya mevcut Binance USD-M/GeckoTerminal mum deposuna dayanır. Katalog hazırlanmamış ve diğer yerel kaynaklar boşsa Grafik kartı kaynak durumunu gösterir.


## V2.0.028 resmi duyuru izinleri

Resmi duyuru adaptörleri, sağlayıcı kullanım izni operatör tarafından doğrulandıktan sonra
`var/official-news-approvals.json` ile kaynak başına açılır. Şema
`alodbe.official_news_approvals.v1`. `sources` nesnesinde `tcmb`, `ecb`, `sec`, `bea`,
`binance_usdm` veya `solana` için `permission_ref` ve UTC `approved_until_utc` (YYYY-MM-DD)
alanları verilir. İzin tanımlı olmadığı veya süresi bittiği zaman dış istek yapılmaz.
İzinli yerel haber snapshot akışı kullanılabilir.
