# ALODBE 2.0 — Mimari

```
                 ┌──────────────────────── tek süreç, :8710 ────────────────────────┐
 PWA (React) ──► │ FastAPI routes ─► Services (build_services)                      │
                 │   health  markets  risk  paper  ai  data                          │
                 │                                                                   │
                 │  MarketRegistry ── 6 bağımsız MarketEngine                        │
                 │        │ validate_order (paper zorunlu)                           │
                 │        ▼                                                          │
                 │  PaperLedger.place_order ──► RiskManager.check ──► fill / reject  │
                 │        │                                                          │
                 │  DataSourceRegistry ── DataSourceAdapter (CSV, …)                 │
                 │  AI Academy: IntegrationRegistry ─ ModelRegistry ─ TrainingService │
                 │  Office bridge (mevcut AI ofis için sözleşme, not_connected)       │
                 │                         SQLite WAL (var/alodbe.db)                │
                 └───────────────────────────────────────────────────────────────────┘
```

## Emir akışı (paper)

1. API `OrderBody` alır; `mode: live` → `LiveTradingForbiddenError` → 403.
2. Motor `validate_order`: taraf, miktar adımı, tam hisse, sembol biçimi, `price_source`.
3. Tek `BEGIN IMMEDIATE` işlemi içinde: hesap anlık görüntüsü → `RiskManager.check`
   → (spot piyasalarda) nakit kontrolü → emir kaydı → dolum + pozisyon + nakit.
4. Reddedilen emir de gerekçeleriyle kaydedilir.

## Risk kontrolleri

Her emirde: canlı mod yasağı · seans. Yalnızca riski artıran emirlerde: kill switch ·
piyasa durdurma (`trading_enabled=false`) · emir tutarı · pozisyon tutarı · açığa satış ·
hesap başına açık pozisyon sayısı · BEALOD için tüm hesaplarda toplam en fazla 5 açık
pozisyon · piyasa toplam maruziyeti (tüm hesaplar) · kaldıraç (brüt maruziyet / özsermaye)
· günlük zarar · drawdown · eski fiyat işareti.

* Özsermaye işaretlemesi: işlem gören sembol emrin doğrulanmış sunucu kotasyonuyla,
  diğer pozisyonlar son dolum fiyatı veya `mark_position` ile doğrulanmış taze sunucu
  kotasyonuyla değerlenir (`marked_at`, `mark_source`). İşaret piyasa bazlı sınırdan
  (`max_mark_age_seconds`; kripto 120 sn, hisse 900 sn) eskiyse yeni risk açılmaz; bu
  kontrol aynı piyasadaki tüm hesapların pozisyonlarını kapsar. Uzun pozisyon yalnızca
  satış (bid), kısa pozisyon yalnızca alış (ask) kotasyonuyla işaretlenir.
* Günlük zarar = gün başı özsermaye − şimdiki özsermaye (gerçekleşmemiş K/Z, komisyon ve
  funding dahil), emir komisyonu da düşülerek değerlendirilir. Gün başı, gece yarısı
  (hisselerde son seans kapanışı) civarındaki taze özsermaye işaretinden veya hesabın o
  gün açılmasından gelir; bilinmiyorsa `day_start_equity_unknown` ile yeni risk açılmaz.
  Drawdown = kayıtlı tepe özsermayeye göre, komisyon sonrası.
* Aynı `client_key` ile ikinci emir yeni dolum üretmez (`duplicate_key`); sıfırı geçen
  (long→short) emir yeni risk sayılır.
* Kill switch kapsamı: bu ALODBE defterindeki tüm piyasaların riski artıran Paper
  emirleri. Pozisyon küçültme/kapama emirleri kill switch, piyasa durdurma ve emir
  tutarı limitine takılmaz. Dış süreçleri (ETRE) durdurmaz; onlar yalnızca gözlemlenir.
* Tüm kontroller ve piyasa genelindeki sayımlar aynı `BEGIN IMMEDIATE` yazma işlemi
  içinde okunur; eşzamanlı emirler sınırı aşamaz.
Limitler piyasa spesifikasyonunun üstüne çıkamaz (ör. BIST'te short, NASDAQ'ta >1x).

## Muhasebe

`cash -= signed_qty * price + fee`; `equity = cash + Σ qty * last_price`.
`apply_fill` ortalama maliyet ile gerçekleşen K/Z'yi hesaplar (artırma, azaltma,
kapama, yön değiştirme). Tüm tutarlar `Decimal`, SQLite'ta TEXT.

## AI Academy

`AIIntegration` = statik tanımlayıcı + gerçek duruma dayalı statü:
`find_spec` ile paket var mı → adaptör uygulanmış mı. Eğitim yalnızca `READY` +
`train` yeteneği varsa kuyruğa alınır; veri kayıtlı bir adaptörden yüklenir; metrikler
yalnızca biten işten yazılır. Tek işçili kuyruk; katalog entegrasyonları ayrı bir alt
süreçte (`alodbe.ai.training_worker`) süre (`ALODBE_TRAINING_TIMEOUT_S`, varsayılan 3600)
ve tepe bellek (`ALODBE_TRAINING_MAX_RSS_MIB`, varsayılan 4096) sınırıyla eğitilir;
sınır aşılırsa süreç öldürülür, iş `failed` olur. Ana bilgisayarda boş bellek kabul
eşiğinin yarısının altına inerse çalışan iş durdurulur. Yeniden başlatmada yarım kalan
işler `interrupted_by_restart` olarak kapatılır. Eğitilmiş model yerinde yeniden
eğitilmez (yeni sürüm kaydedilir); hiçbir model otomatik terfi etmez ve hiçbiri emir
yetkisi taşımaz.
Ağır paketler `pyproject.toml` içinde opsiyonel extra'dır.

## Piyasalar

| id | Para | Seans (yerel) | Short | Maks. kaldıraç |
|---|---|---|---|---|
| binance_futures | USDT | 7/24 | Evet | 5x |
| bealod_solana | USD | 7/24 | Hayır | 1x |
| bist | TRY | 10:00–18:00 Europe/Istanbul | Hayır | 1x |
| nasdaq | USD | 09:30–16:00 America/New_York | Evet | 1x |
| nyse | USD | 09:30–16:00 America/New_York | Evet | 1x |
| xetra | EUR | 09:00–17:30 Europe/Berlin | Hayır | 1x |

## Otomatik Paper yürütme (V2.0.014)

`alodbe/auto/`: her piyasa için bir `AutoPaperWorker` (ayrı thread, kalp atışı, döngü kilidi,
hata sonrası üstel bekleme). Döngü: ön kontrol → mutabakat (`auto_paper_trades` ↔ pozisyon)
→ açık işlemler (taze yan-doğru işaret, Binance funding, SL/TP/sinyal çıkışı, `exit:<id>`
anahtarı) → girişler (seans, kill switch, taze sonda kotasyonu, risk bazlı boyut, likidite,
`entry:<piyasa>:<sembol>:<yön>:<sinyal zamanı>` anahtarı) → olaylar → özsermaye işareti.
Dolumlar `after_fill` kancasıyla aynı yazma işlemi içinde işlem kaydına ve kapanışta
Academy geri bildirimine yazılır; böylece yeniden başlatmada çift emir veya kayıp kayıt olmaz.

Kaynaklar: Binance bookTicker + ETRE sinyal dosyası sözleşmesi (`alodbe.etre_signal.v1`),
BEALOD Jupiter boyutlu kotasyon + Solana slot zamanı (yanıt zamanı piyasa zamanı sayılmaz),
hisseler için lisanslı operatör kotasyon dosyası (`alodbe.quote_feed.v1`) + kapanmış günlük
barlarla SMA20/50. V131 ve OHLCV yürütme fiyatı olarak kullanılmaz. Durumlar: STOPPED, WARMUP,
READY, AUTO_PAPER_RUNNING, HOLD, RISK_STOP, DATA_STALE, BLOCKED, ERROR.
