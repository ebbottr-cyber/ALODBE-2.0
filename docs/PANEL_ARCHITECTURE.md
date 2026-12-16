# Panel mimarisi

FastAPI tek uygulama sürecinde, varsayılan `127.0.0.1:8710` üzerinde SPA ve API sunar. `backend/alodbe/config.py` ile `scripts/windows_deploy.py` varsayılan portu 8710 olarak doğrular. React/TypeScript/Vite, hash rotaları ve sayfa düzeyinde lazy import kullanır. Piyasa geçişinde önceki ekran bileşeni unmount edilir. Uzun listeler yeni analitik uçlarda sunucuda kursörle sayfalanır. Tabloların yatay kaydırması kendi kapsamındadır.

## Veri sınırları

- `paper_accounts`, `paper_positions` ve `paper_fills` tek mevcut WAL veritabanındadır. Yeni dolum uç noktası `query_only` bağlantısı kullanır ve hesabı, piyasa kimliğini ve para birimini yanıta dahil eder.
- V131 arşivi `mode=ro` ve `query_only` ile açılır. Katalog, uygulamaya ait ayrı SQLite dosyasıdır. Piyasa, venue, enstrüman ve zaman dilimi birbirine karışmadan kullanılır. Arama V131 veri tablosu yerine türetilmiş metadata üzerinde çalışır.
- Teknik tarama, en çok 16 seri ve 65 kapanmış günlük mum. Kursör enstrüman kimliğidir. Sıralama seçilen sayfa içindedir.
- Cross-Asset, her kaynak için en çok 500 kapanmış günlük mum. Ardışık başlangıç ve bitiş zamanları eşit getirileri kullanır. Seçili gecikme, ortak gözlem dizisinde −5…+5 adım uygular. Eşleşme azsa değer dönmez.
- Tarama ve korelasyon mevcut araştırma kapasitesi kapısını paylaşır. Kod bu işler için worker başlatmaz. SQLite şema sürümü değişmedi.
- DCF/Reverse DCF operatörün serbest nakit akışı ve oran varsayımlarından `Decimal` hesap yapar. Kayıt veya fiyat hedefi üretmez.
- AI Office köprüsü, Auto Paper supervisor/worker, execution, aktivasyon ve ledger mutasyon yolları tabandaki sürümdedir. Yeni API uçları bu katmanlara çağrı veya yeni yazma yetkisi eklemez.

## Tarayıcı ve dağıtım

Korumalı API erişimi mevcut operatör bearer token ile yapılır. Token bellekte tutulur. Tarayıcı tercihleri ve V131 enstrüman listeleri yerel saklanır. Service worker public HTML, ikon ve hash’li giriş varlıklarını saklar. Çevrimdışı açılış yerel giriş kabuğuna kadar çalışır. Vite dinamik rota paketlerini çevrimiçi ihtiyaç üzerine indirir. Üretim servis ayarı ve port seçimi Windows paketinin mevcut mekanizmasındadır.
