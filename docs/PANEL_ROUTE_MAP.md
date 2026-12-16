# Panel rotaları

Rota her zaman ana origin üzerindeki `/#/<id>` biçimindedir. Piyasa derin bağlantıları `?symbol=<exact-id>&timeframe=<tf>` alır. Bu parametreler V131 geçmiş grafiği için ekran seçimidir. Her korumalı rota giriş gerektirir.

| Rota | Panel | Birincil API |
|---|---|---|
| `home` | Ana Sayfa | `GET /api/dashboard` |
| `bist`, `nasdaq`, `nyse`, `xetra` | Dört hisse piyasası terminali | `/api/markets/{market_id}`, `/api/auto-paper/{market_id}`, `/api/data/chart`, `/api/academy/replays`, Paper/Risk |
| `binance_futures` | Binance Futures USDM | Piyasa terminali API’leri + `/api/data/observations/binance/{symbol}` |
| `bealod_solana` | BEALOD Solana | Piyasa terminali API’leri + `/api/data/observations/solana/{mint}`, `/api/data/bealod/candidates` |
| `watchlists` | İzleme Listeleri | `/api/data/instruments`, tarayıcı saklama |
| `equity` | Hisse Tarayıcı / SMA araştırması | `/api/markets/{market_id}/equity-research` |
| `radar` | Opportunity Radar | `/api/research/technical-scan` |
| `valuation` | Finansal Analiz | `POST /api/research/valuation/dcf` |
| `news` | Haber Merkezi | `/api/research/news` |
| `reports` | Araştırma Raporları | `/api/data/history`, `/api/risk` |
| `correlation` | Varlıklar Arası Korelasyon | `/api/data/instruments`, `/api/research/cross-asset` |
| `models` | AI Research / Modeller | `/api/ai/integrations`, `/api/ai/models` |
| `ai` | Merkezi Akademi | `/api/ai/jobs`, `/api/academy/learning`, `/api/academy/requests`, `/api/academy/optimizations` |
| `replay` | Replay ve Backtest | `/api/academy/replays` |
| `paper` | Paper portföyü | `/api/paper/accounts`, `/api/research/paper-fills/{account_id}` |
| `risk` | Risk Yönetimi | `/api/risk`, mevcut `POST /api/risk/kill-switch` |
| `data` | Veri Kaynakları | `/api/data/sources`, `/api/data/quality`, `/api/data/history` |
| `system` | Sistem Sağlığı | `/api/health/detailed` |
| `markets` | Ayarlar ve piyasa özellikleri | `/api/markets`, mevcut ETRE ve BEALOD salt okunur durum uçları |
| `office` | Mevcut AI Office durum ekranı | Mevcut `/api/office/status` ve `/api/office/snapshot` |

Command palette ekran adı ile gezinir ve seçilen piyasada `/api/data/instruments` üzerinden katalog sonuçlarını sayfalar.
