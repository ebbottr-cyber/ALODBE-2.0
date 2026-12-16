# BEALOD keşif ve Paper güvenlik zinciri

Dinamik keşif GeckoTerminal ve DEX Screener için ayrı operatör izinleri ister. DEX Screener için `ALODBE_BEALOD_DEX_APPROVED` varsayılan olarak kapalıdır. Kaynak 403, 418 veya 429 döndürdüğünde tarayıcı bekler ve varsa `Retry-After` süresini uygular. GeckoTerminal onayı varsa kendi uç noktalarından keşif yapabilir. Bir sağlayıcının erişim kararı diğer sağlayıcının erişim izinlerini değiştirmez.

Risk kontrol bütçesi en uzun süre önce denenmiş mint’lere gider. Başarısız RPC denemeleri de SQLite’a yazılır. Piyasa eşiklerini geçen iki havuza kadar, Jupiter aynı mint ve havuzla doğrulanmış doğrudan kotasyon sağlayana kadar kontrollü değerlendirme yapılabilir. Alt havuz seçeneği de aynı likidite, hacim, yaş, otorite ve maliyet kontrollerinden geçer.

Yeni Paper girişi güncel aday kanıtı, yeniden doğrulanmış mint ve aynı havuzda gerçekleşebilir tam miktar için alış ve satış kotasyonu gerektirir. Komisyon ve kayma dâhil gidiş-dönüş maliyeti mevcut sınırı aşarsa giriş engellenir. Statik izleme kaydı tek başına giriş izni vermez. Açık pozisyonlar girişte kayıtlı havuzla yeniden yüklenir. İmzalı satış simülasyonu, holder yoğunluğu ve likidite kilidi uygulanmadığı durumlarda bilinmiyor olarak kalır.
