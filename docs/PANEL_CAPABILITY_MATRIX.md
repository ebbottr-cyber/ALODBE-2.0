# ALODBE Financial Intelligence Terminal yetenek matrisi

Karşılaştırma tabanı `855c3b76bcefd61771251c9935802cf103333747adb55c6c9a486ebfa7702529`. Durumlar dağıtımın canlı veri izinlerinden bağımsız olarak kod ve bu çalışmada toplanan test kanıtını sınıflandırır. `VERIFIED` ilgili yerel test geçti, `IMPLEMENTED` kod var ve kapsamlı çalışma zamanı kabulü bekliyor, `PARTIAL` kapsamın bir bölümü var, `NOT_IMPLEMENTED` işlev eksik, `BLOCKED` gerekli kaynak veya ortam yok ve `DEPRECATED` güncel panelden çıkarılmış eski işlev anlamındadır.

## Dal ve kaynak denetimi

| Dal | İncelenen baş | Kaynak kodunda bulunan fark |
|---|---|---|
| `develop` | `28da84b8` | Temel paketleme ve ilk backend. Varsayılan GitHub dalı. |
| `feature/v2.0.023-academy-optimization` | `eea16962` | Academy, yürüyen pencere optimizasyonu, model sonuçlarının araştırma ayrımı. Aynı baş `claude/clever-einstein-p70sw8` dalında. |
| `feature/v2.0.024-professional-terminal` | `58abb040` | Terminal özeti, piyasa şeridi, mobil gezinme ve worker ayrıntıları. Academy üstüne kurulmuş. |
| `feature/v2.0.025-market-terminals` | `5420ae51` | Professional Terminal ile ortak atadan ayrılan dört frontend commit’i. Fark `MarketsPanel.tsx` içinde seçili piyasa, model, engel, pozisyon ve düşüş bilgilerini ekler. |
| `feature/v2.0.025-market-data-recovery` | `855c3b76` | Professional Terminal üstüne altı ayrı panel, geçmiş grafik, izole replay, Binance stream/yedek REST, Solana keşif ve daha güncel Windows paket akışı. Seçilen taban. |

Market Terminals dalının panel değişiklikleri ayrı bir ekran olarak birleştirilmedi. Seçilen tabandaki `MarketScreen` zaten modeli, piyasa bazlı pozisyonları ve engeli gösterir. Düşüş hem dashboard piyasa hesabında hem Auto Paper verisinde izlenebilir. GitHub aramasında daha yeni bir V2.0.026/027 dalı görülmedi. Bulunan PR [#1 (bekleyen taslak)](https://github.com/ebbottr-cyber/ALODBE-2.0/pull/1) erken veri güvenliği dalından `develop` dalına açılmıştır.

## Sürüm kapsamı

| Alan | Durum | Panel, API ve veri kanıtı | Eksik kapsam |
|---|---|---|---|
| Kabuk, navigasyon ve global arama | VERIFIED | Kalıcı hash rotaları, komut paleti, piyasa seçici, V131 katalog araması, açık/koyu tema. `App`, `InstrumentBrowser`, `/api/data/instruments` | İngilizce kabuk ve navigasyon metinleri. Mevcut panellerin tam çevirisi, kaynaklanmış global fiyat ticker’ı, bildirim merkezi, widget çalışma alanları eksik. |
| Ana sayfa ve para birimi ayrımı | PARTIAL | `TerminalHome` → `/api/dashboard`, paper ledger, worker, Academy ve izinli yerel haber. `test_dashboard.py` | Canlı MTM, kur dönüşümü, canlı equity, breadth, heatmap, makro takvim ve performans karşılaştırması eksik. |
| Altı piyasa terminali | PARTIAL | Piyasa kimliğine göre worker, ledger, risk, kaynak, geçmiş mum ve equity replay. `test_six_market_isolation.py` ve katalog-grafik fixture | Piyasaların canlı fiyatları ve kapsamları kurulu kaynaklara bağlı. Tüm talep edilen alt sekmeler ve temel veri yok. |
| Grafik ve teknik analiz | PARTIAL | Mum, çizgi, alan, OHLC, Heikin Ashi ve hacim. Crosshair, pencere, pan kaydırıcısı, genişletme, SMA20/50. Kaynak, para birimi, son mum, yaş ve timeframe. | Senkron grafik, çizim, alarm, 30m/1W/1M ve tüm indikatör çizimleri eksik. |
| Hisse araştırması ve finansal oranlar | PARTIAL | Mevcut SMA20/50 araştırma ve simülasyon + V131 tarayıcı. | Arşiv fiyat/mum verir. Gelir tablosu, bilanço, temettü, şirket profili ve oranlar için doğrulanmış veri kaynağı yok. |
| Değerleme | PARTIAL | Finansal Analiz → `POST /api/research/valuation/dcf`, Decimal DCF, Reverse DCF ve 3×3 duyarlılık. `test_terminal_research.py` | Girdiler operatör varsayımıdır. Otomatik finansal tablolar, çarpanlar, Piotroski, Altman ve ileriye dönük şirket tahminleri eksik. |
| Tarayıcı, Opportunity Radar ve hacim göstergeleri | PARTIAL | `GET /api/research/technical-scan`, sayfalı günlük momentum, SMA trendi, breakout, hacim anomalisi, RSI, MFI, OBV, A/D ve örneklem VWAP. CSV ve grafik geçişi. | Piyasa geneli sıralama, çok ölçütlü temel filtreler, kayıtlı tarama, volatilite sıkışması, haber etkisi ve konsensüs eksik. |
| Binance Futures USDM | PARTIAL | İzinli public bookTicker bid/ask, WebSocket durumu ve guarded REST fallback. UI `/api/data/observations` ve `/api/data/observations/binance/{symbol}`. ETRE ayrı durum. | Mark/index, funding, OI, depth ve likidasyon akışı yok. Canlı erişim ve orijinal ETRE bağımsız doğrulaması bu çalışmada yok. |
| BEALOD Solana | PARTIAL | İzinli havuz gözlemi ve son DB adayları. Mint, havuz, likidite, hacim, risk notları ve round-trip quote kaydı. Kaynak ve zaman damgaları. | Holder yoğunluğu, likidite kilidi ve imzalı satış simülasyonu UNKNOWN. Canlı kaynak bu ortamda onaysız. |
| AI Research ve Academy | PARTIAL | `/api/ai/integrations`, jobs, metrics, model/artifact registry. Academy öğrenme, PSI, öneri ve walk-forward. İzole opsiyonel adaptörler. | Artefakt/metric karşılığı mevcut olduğunda görünür. Ek ML kütüphaneleri bu ortamda koşulmadı. Kalibrasyon ve deney/feature lineage kapsamı eksik. |
| AI Consensus | BLOCKED | Her modelin eğitim/validasyon/test metrikleri kanıt olarak kalır. | Aynı hedef ve zaman ufkunda kalibre OOS tahmin kayıtları gerekli. |
| Haber ve sentiment | PARTIAL | `GET /api/research/news` aynı izinli yerel snapshot okuyucusu. HTTPS kaynak, yayın ve snapshot zamanları. | Kaynak bu ortamda yok. KAP, makro takvim, FinBERT, sentiment ve olay adaptörleri yok. |
| Macro ve Market Regime | NOT_IMPLEMENTED | Statik seans takvimi ve sınırlı teknik trend ölçüsü var. | Makro seriler, rejim geçmişi ve geçiş güveni eksik. |
| Cross-Asset | PARTIAL | `GET /api/research/cross-asset`, birebir başlangıç/bitiş UTC eşleşmesi, minimum 30 getiride Pearson, beta ve seçili −5…+5 gözlem gecikmesi. | Rolling, çoklu test, sektör rotasyonu ve takvim günü bazlı gecikme eksik. |
| Portföy ve performans | PARTIAL | Paper hesap ve pozisyon, para birimine göre özet, `GET /api/research/paper-fills/{account_id}` sayfalı dolum, komisyon, K/Z ve kaynak. REPLAY ayrı. | Mark-to-market, benchmark/Paper equity zaman serisi, funding ve ileri performans oranlarının tamamı eksik. |
| Portföy Intelligence | NOT_IMPLEMENTED | Risk limitleri ve hesap görünümü mevcut. | Frontier, risk parity, Monte Carlo, faktör ve stres çalışmaları eksik. |
| Risk merkezi | PARTIAL | Merkezi limitler ve mevcut iç Paper kill switch. Dış ETRE kapsamı ayrı. | VaR/ES, portföy korelasyon riski, exposure ve tüm risk nedenlerinin toplu ekranı eksik. |
| Strateji laboratuvarı ve Backtest | PARTIAL | Mevcut replay, SMA simülasyonu, VectorBT/Nautilus adaptörleri, walk-forward, baseline ve 2× maliyet stresi. | Tüm stratejiler, Monte Carlo, rejim performansı ve parametrik hassasiyet matrisi eksik. |
| Data Intelligence | PARTIAL | Yerel kaynak sağlığı, örneklem kalite raporu, V131 türetilmiş katalog toplamları ve tarih kapsamı. | Üretimde download/feature süreçlerine erişim yok. Gerçek feature ilerlemesi, lineage ve kapsamlı runtime doğrulaması eksik. |
| Research Copilot | PARTIAL | V131 kapsamı ve Paper risk limitleri için deterministik, kaynak ve yöntem bilgili rapor. CSV ve yazdır/PDF. | Diğer rapor türleri ve sunucu tarafı PDF üretimi yok. |
| İzleme listeleri, bildirim ve alarm | PARTIAL | Tarayıcıya özel çoklu liste, favori liste, V131 sembol notu, grafiğe geçiş. | Fiyat, hacim, RSI, drift ve eğitim bildirimleri ile PWA push eksik. |
| Sistem merkezi | PARTIAL | `/api/health/detailed`, API/SQLite durumu, sürüm, veri/adaptör/worker ve RAM eşikleri. | Windows CPU/disk ölçümü, yedek zamanı, commit SHA alanı ve üretimde profil doğrulanmadı. |
| Mobil ve güvenlik | PARTIAL | PWA kabuğu, PNG ikonlar, API için no-store, token yalnız bellek, ham piyasa verisi çevrimdışı önbelleğine alınmaz. | Gerçek iPhone Safari ve Android cihaz kurulumu ile production rate-limit doğrulaması yok. |
| Auto Paper panel kontrolü | DEPRECATED | Piyasa ekranlarındaki start/stop eylemleri kaldırıldı. Operatör sistemi ve mevcut süreçler ayrı kalır. | Panel bu motorları yalnızca gözlemler. |

Piyasa verisi bulunmayan ekranlar boş veri veya kaynağa bağlı durum gösterir. Test fixture, üretim verisi ve senaryo varsayımları ayrı kanıt türleridir.
