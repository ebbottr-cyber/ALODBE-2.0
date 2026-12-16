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
