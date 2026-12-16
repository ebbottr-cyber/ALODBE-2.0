# ALODBE 2.0 — V2.0.025 test raporu

Bu rapor paketle birlikte gelir ve **commit öncesi yerel** sonuçları içerir. Windows CI
sonuçları (backend ubuntu/windows, frontend, Windows paket kurulum + güncelleme +
geri alma) GitHub Actions çalıştırmasının günlüğündedir ve paketle aynı artefakta
`ALODBE-2.0-V2.0.025-windows-update-test.log` olarak yüklenir. CI günlüğünde
`WINDOWS_UPDATE_PASS` görülmeyen bir paket kurulmamalıdır.

## Yerel sonuçlar (Linux, Python 3.12)

| Kontrol | Sonuç |
|---|---|
| Backend pytest | 394 geçti, 6 atlandı (isteğe bağlı ML/RL/simülasyon kütüphaneleri bu ortamda kurulu değil; Windows FULL profil CI'da zorunlu çalışır) |
| ruff check / format | temiz |
| Frontend typecheck / vitest / build | geçti / 14 test geçti / geçti |
| PowerShell betikleri ayrıştırma | geçti |

## Fixture testleri (ağ yok)

Aşağıdaki testlerin **hiçbiri gerçek bağlantı testi değildir**; tüm yanıtlar test içinde
üretilen sahte (fixture) verilerdir.

* Veri kaynakları: GeckoTerminal ayrıştırıcı, trending/new pools tekilleştirme,
  DEX Screener yedeği, 403/429 bekleme ve Retry-After, zaman aşımı ve bozuk veri,
  GeckoTerminal ayrı onay (`tests/test_gecko_discovery.py`); Binance WS ayrıştırıcı,
  hatalı/eski/gelecek tarihli fiyat reddi, sıra dışı olay (`tests/test_binance_stream.py`).
* Bağlantı ve yaşam döngüsü: bağlam yöneticisi olmayan WebSocket nesnesi, soketin
  kapanması, `stop()` ile bekleyen `recv`'in açılması ve iş parçacığının bitmesi,
  kopuşta önbelleğin temizlenmesi, üstel yeniden bağlanma (2→60 sn), 418/429 bekleme,
  REST yedeği, WS/REST kaynak kimliklerinin ayrı tutulması, WS onayının REST onayından
  bağımsız olması, servis kapanışında iş parçacığının durması.
* İzolasyon ve defter: altı piyasa için ayrı hesap/para birimi/worker, piyasa başına
  risk sınırı, gerçek emirlerin her yerde kapalı olması
  (`tests/test_six_market_isolation.py`), defter mutabakatı (mevcut
  `test_auto_paper_e2e.py`).
* Replay: ileriye bakma (look-ahead) yokluğu, sonraki açılışta dolum, merkezi risk
  boyutlandırması (hepsini yatırma yok), risk sınırlarının girişleri engellemesi,
  boşlukta stop dolumu, komisyon/kayma, trailing stop, yeterli örnek olmadan
  Sharpe/Sortino verilmemesi, veri boşluğu ve kurumsal işlem uyarısı, tekrarlanabilirlik,
  replay/canlı defter ayrımı, piyasa başına ayrı simülasyon, tarih aralığı ve zaman
  dilimi, araştırma kapısı (`tests/test_equity_replay.py`).
* Academy ve AI: LIVE_PAPER işaretleme ve kaynak kaydı, tekrar geri bildirimin
  engellenmesi; eğitim izolasyonu, terfi/geri alma ve RAM koruması mevcut testlerde
  (`test_training_isolation.py`, `test_promotion.py`, `test_resources.py`); XGBoost ve
  FreqAI'nin "entegre değil" olarak listelenmesi.
* Platform: PWA/API birim testleri, Windows paket bütünlüğü, güncelleme, elle yedek ve
  geri alma (`tests/test_windows_update.py`, `tests/test_windows_deploy_config.py`).

## Gerçek bağlantı testleri

| Kaynak | Durum |
|---|---|
| Binance USD-M bookTicker WebSocket / REST | NOT_RUN (CI ve geliştirme ortamında ağ erişimi yok) |
| GeckoTerminal | NOT_RUN |
| DEX Screener | NOT_RUN |
| Jupiter / Solana RPC | NOT_RUN |
| Hisse canlı bid/ask akışı | BLOCKED (izinli ücretsiz kaynak yok) |

Bu kaynaklar kurulumdan sonra operatör onayıyla ve VPS üzerinde ayrıca doğrulanmalıdır.
