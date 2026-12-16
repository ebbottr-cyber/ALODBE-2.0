# Panel güvenlik denetimi

| Kontrol | Durum ve kanıt |
|---|---|
| Gerçek emirler | VERIFIED. `core/safety.py` içinde `LIVE_TRADING_ENABLED = False` ve live mod reddi. `test_safety.py`, `test_api.py`, `test_six_market_isolation.py`. Windows manifestinde `real_orders_allowed: false`. |
| Auto Paper ve ledger | VERIFIED. `auto/`, `paper/`, `api/routes/auto.py`, `api/routes/paper.py`, `services.py` ve `core/db.py` taban diff’i boş. Piyasa ekranında start/stop yok. Mevcut kill switch iç Paper güvenlik kontrolü olarak görünür. |
| V131 | VERIFIED fixture. `mode=ro`, türetilmiş katalog ve SHA eşdeğerliği sağlayan arşiv baytlarının önce/sonra karşılaştırması. Üretim arşivi NOT_RUN. |
| AI Office | VERIFIED diff. `office/` ve `api/routes/office.py` tabana göre aynı. Yeni araştırma özellikleri Office çağrısı yapmaz. |
| Authentication | VERIFIED. Korumalı araştırma uçları mevcut middleware ile yetki gerektirir. Header ve yanıt no-store özellikleri test edildi. Token tercih saklama alanında veya URL’de bulunmaz. |
| Veri izolasyonu ve SQL | VERIFIED fixture. Piyasa/adaptör sözleşmesi ve parametreli SQLite. Metadata arşive yazmaz. Yeni dolum sorgusu `query_only`. |
| XSS ve rapor export | PARTIAL. React işaretleme escape eder. Haber linkleri mevcut HTTPS snapshot denetiminden geçer. CSV metni formül başlangıçlarında etkisizleştirilir. Bağımsız pentest yapılmadı. |
| PWA ve build | Bkz. browser test raporu. Cache allowlist public HTML, PNG/SVG ve hash’li JS/CSS. API, Authorization başlıklı ve cross-origin istekler cache dışında. |
| Üretim rate limit ve sistem bilgisi | PARTIAL. Araştırma kapısı uzun yerel işleri sınırlar ve girişler boyut kontrollüdür. Üretim proxy rate limit kapsamı doğrulanmadı. Mevcut bazı sağlık/adapter yanıtları yerel dosya yolu tanısı taşıyabilir. |
