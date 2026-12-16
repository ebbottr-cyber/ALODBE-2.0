# Değişiklik günlüğü

## V2.0.027

- Kalıcı piyasa ve araştırma rotaları, Türkçe/İngilizce gezinme, temalar, komut paleti ve V131 sembol araması.
- Salt okunur Auto Paper piyasa ekranları, Binance/Solana gözlem verileri, BEALOD aday kayıtları ve genişletilmiş geçmiş grafik.
- Sayfalı tarihsel Opportunity Radar, temel hacim/teknik ölçümler, Cross-Asset Pearson, DCF/Reverse DCF, Haber Merkezi ve Paper dolum geçmişi.
- Yerel çoklu izleme listeleri, iki deterministik araştırma raporu, CSV ve yazdır/PDF.
- Türetilmiş V131 kapsamı, public PWA kabuğu, mobil düzeltmeler, yeni araştırma fixture’ları ve ayrı Chromium taraması.
- Kurulum mekanizması ve SQLite şeması V2.0.025 ile uyumlu. Bu paket üretim kabulü bekleyen sürüm adayıdır.

### Haber ve grafik güncellemesi

- Haber Merkezi, TCMB, ECB, SEC ve BEA resmî duyuru akışlarından başlık ve kaynak bağlantısı gösterir. BIST ekranında Türkiye akışı açılır. Yalnızca tarihi verilen TCMB duyurularında yayın saati boş tutulur.
- İzinli yerel haber snapshot’ına gelen etki değerlendirmeleri strateji adı ve değerlendirme zamanı ile gösterilir. Bu çıktı salt okunur araştırma kaydıdır.
- Altı piyasa ekranı açıldığında uygun kayıtlı mum serisi otomatik seçilir. Tarih/fiyat eksenleri, OHLC, hacim, trend çizgisi ve fiyat bölgesi araçları eklenmiştir.
- Piyasa bazlı duyurular altı terminalde de grafiğin altındadır. NASDAQ ve NYSE için SEC/BEA, XETRA için ECB, Binance Futures için USD-M listeleme duyuruları ve BEALOD için Solana ekosistem haberleri gösterilir.
