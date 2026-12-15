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

kill switch · piyasa kapalı/devre dışı · seans · emir tutarı · pozisyon tutarı · açığa
satış · açık pozisyon sayısı · kaldıraç (brüt maruziyet / özsermaye) · günlük zarar
(piyasanın yerel gece yarısından beri gerçekleşen K/Z − komisyon). Riski azaltan emirler
(pozisyon küçültme) pozisyon/kaldıraç/günlük zarar limitlerine takılmaz.
Limitler piyasa spesifikasyonunun üstüne çıkamaz (ör. BIST'te short, NASDAQ'ta >1x).

## Muhasebe

`cash -= signed_qty * price + fee`; `equity = cash + Σ qty * last_price`.
`apply_fill` ortalama maliyet ile gerçekleşen K/Z'yi hesaplar (artırma, azaltma,
kapama, yön değiştirme). Tüm tutarlar `Decimal`, SQLite'ta TEXT.

## AI Academy

`AIIntegration` = statik tanımlayıcı + gerçek duruma dayalı statü:
`find_spec` ile paket var mı → adaptör uygulanmış mı. Eğitim yalnızca `READY` +
`train` yeteneği varsa kuyruğa alınır; veri kayıtlı bir adaptörden yüklenir; metrikler
yalnızca biten işten yazılır. Tek işçili `ThreadPoolExecutor` (düşük kaynak).
Ağır paketler `pyproject.toml` içinde opsiyonel extra'dır.

## Piyasalar

| id | Para | Seans (yerel) | Short | Maks. kaldıraç |
|---|---|---|---|---|
| binance_futures | USDT | 7/24 | Evet | 20x |
| bealod_solana | SOL | 7/24 | Hayır | 1x |
| bist | TRY | 10:00–18:00 Europe/Istanbul | Hayır | 1x |
| nasdaq | USD | 09:30–16:00 America/New_York | Evet | 1x |
| nyse | USD | 09:30–16:00 America/New_York | Evet | 1x |
| xetra | EUR | 09:00–17:30 Europe/Berlin | Hayır | 1x |
