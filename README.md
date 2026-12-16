# ALODBE 2.0

Çoklu piyasa, yapay zekâ destekli, profesyonel trading terminali. Sıfırdan yazılmıştır;
eski Cyberbot kodu kullanılmaz.

> **Durum: V2.0.028 Windows güncelleme adayı (paket sürümü 2.0.28).** Kaynak kodu Paper ve
> araştırma moduyla sınırlıdır. Fixture ile geçen uçtan uca testler ve CI, VPS'deki
> otomatik botların gerçek kaynaklarla çalıştığını veya piyasa performansını kanıtlamaz.

V2.0.027 kapsamı ve çalışma kanıtı [yetenek matrisinde](docs/PANEL_CAPABILITY_MATRIX.md)
ve [panel test raporunda](docs/PANEL_TEST_REPORT.md) yer alır.
V2.0.028 kapsamı [ilerleme kaydında](FINAL_PROGRESS.md) izlenir. Windows paketi için [güncelleme, yedek ve geri alma adımlarına](docs/PANEL_WINDOWS_UPDATE.md) bakın.

- Altı piyasa, merkezi iç risk yönetimi, ayrı para birimli Paper defteri.
- Her piyasa için operatör onaylı otomatik Paper worker'ı: taze fiyat → strateji →
  merkezi risk → Paper emir → SL/TP çıkışı → K/Z → Academy geri bildirimi.
  Doğrulanmış kaynak yoksa piyasa `BLOCKED` kalır ve eksik halkayı adlandırır.
- Binance USD-M: ETRE sinyal dosyası veya ayrı adlı, ETRE olmayan `ALODBE_TREND_V1`
  (kapanmış mumlar, likidasyon mesafesine göre kaldıraç). Orijinal ETRE kaynağı bu
  depoda yoktur; entegre edilmemiştir.
- BEALOD: token tarayıcı, mint yetkisi/Token-2022 uzantı kontrolleri, dinamik izleme
  listesi, USDC/USDT ve SOL havuzları için iki yönlü boyutlu kotasyon. Doğrulanamayan
  riskler (satış simülasyonu, holder yoğunluğu, likidite kilidi) açıkça raporlanır.
- Hisse piyasaları: V131 geçmişi yalnızca ısınma (warmup) için; lisanslı ücretsiz canlı
  kotasyon kaynağı bulunamadığı için otomatik Paper `BLOCKED` kalır.
- V2.0.021: trailing stop, MFE/MAE/sinyal skoru/risk kaydı; ön kontrolü geçmeyen piyasa
  aktive edilemez (`activation_blocked:<neden>`).
- V2.0.022: kazanç/zarar ayrımı, hatalı sinyal oranı, istatistiksel bozulma ve PSI
  sürüklenme analizi (en az 30 işlem); yeniden eğitim/karantina yalnızca öneri kuyruğu.
- V2.0.023: walk-forward strateji optimizasyonu (5 aile, embargo, ayrı son test, maliyet
  stresi, Monte Carlo, baseline karşılaştırması); sonuç rapordur, strateji değiştirmez.
- V2.0.025: Binance bookTicker WebSocket akışı (ayrı operatör onayı, REST yedeği,
  sembol başına önbellek, kopuşta fiyat geçersizleştirme, üstel yeniden bağlanma,
  418/429 Retry-After bekleme); BEALOD için GeckoTerminal trending/new pools (ayrı
  onay, DEX Screener yedeği, 403/429 bekleme, kaynak sağlığı, gerçek işlem tutarında
  round-trip kotasyonu); hisse REPLAY araştırması (SMA20/50, sonraki açılışta dolum,
  merkezi risk boyutlandırması, metrikler, veri boşluğu/kurumsal işlem uyarısı, canlı
  defterden ayrı tablolar); Academy V2 LIVE_PAPER/REPLAY ayrımı; piyasa başına ekranlar.
- Panel: V131 için uygulamaya ait türetilmiş katalog (arşive yazılmaz); `/api/dashboard`
  tam tablo taraması yapmaz.
- LightGBM, River, Qlib, PyTorch, PPO, VectorBT ve NautilusTrader araştırma
  adaptörleri; model aktivasyonu ve gerçek emirler kapalı.
- Birleşik PWA terminali, Hisse Araştırma, Academy, mevcut AI Office köprüsü,
  kaynak kontrolü ve ayrı salt okunur geçmiş veri arşivi.
- Windows paketi: yeni kurulum ve mevcut kurulum için yerinde güncelleme (yedek,
  migration, defter/V131 koruma kontrolü, hata halinde geri dönüş):
  [Kurulum, güncelleme ve geri dönüş rehberi](docs/WINDOWS_INSTALL.md).

FreqAI yoktur. Gerçek veri bağlantıları, canlı fiyatlar, haber kaynağı, ofis ajanlarının
doğrulanması ve otomatik Paper işlem aktivasyonu kurulumdan ayrı kabul adımlarıdır.
Ayrıntılar için [PROJECT_PLAN.md](PROJECT_PLAN.md).

## Hızlı başlangıç

Gereksinimler: Python 3.12, Node.js 20+.

Başlatmadan önce gerçek süreç ortamında `ALODBE_ACCESS_TOKEN` ayarlanmalıdır.
Yerel olarak `python -c "import secrets; print(secrets.token_urlsafe(32))"` ile
rastgele anahtar oluştur; GitHub'a, sohbetlere veya URL'lere yazma. Panelde bu
anahtarla giriş yapılır. `.env.example` yalnızca örnektir, otomatik yüklenmez.
Backend yalnızca loopback adresinde çalışır. Mobil erişim için ayrıca yetkili
HTTPS reverse proxy yapılandırması gerekir.

```bash
# Backend (Linux/macOS)
python3.12 -m venv .venv
.venv/bin/pip install -e "backend[dev]"
.venv/bin/python -m alodbe            # http://127.0.0.1:8710

# Frontend geliştirme (ayrı terminal; /api -> 8710 proxy)
cd frontend && npm ci && npm run dev  # http://localhost:5173

# Üretim: arayüzü derle, backend 8710'dan servis eder
cd frontend && npm run build
```

Windows Server 2022 (PowerShell):

```powershell
.\scripts\build_frontend.ps1
.\scripts\dev_backend.ps1
```

## Testler

```bash
./scripts/test_all.sh        # Windows: .\scripts\test_all.ps1
```

Backend: `ruff` + `pytest`; frontend: `tsc` + `vitest` + `vite build`.
GitHub Actions bunları Ubuntu ve Windows Server 2022 üzerinde çalıştırır.

## API özeti

| Yöntem | Yol | Açıklama |
|---|---|---|
| GET | `/api/health` | Liveness |
| GET | `/api/health/ready` | DB hazır mı (503 değilse) |
| GET | `/api/health/detailed` | Tüm alt sistemlerin gerçek durumu |
| GET | `/api/markets`, `/api/markets/{id}` | Piyasa motorları |
| GET/PUT | `/api/risk`, `/api/risk/limits/{market}` | Risk limitleri |
| POST | `/api/risk/kill-switch` | Kill switch: bu defterdeki tüm piyasalarda riski artıran Paper emirlerini durdurur; pozisyon azaltma/kapama serbesttir; dış ETRE worker'ını durdurmaz |
| GET/POST | `/api/paper/accounts` | Paper hesaplar |
| POST | `/api/paper/accounts/{id}/orders` | Paper emir (sunucu fiyatı zorunlu; istemci fiyatı isteğe bağlı beklenti) |
| GET | `/api/paper/accounts/{id}/positions`, `/orders` | Defter |
| GET | `/api/ai/integrations` | AI Academy entegrasyon durumu |
| GET/POST | `/api/ai/models`, POST `/api/ai/models/{id}/train` | Model kayıt / eğitim |
| GET | `/api/ai/jobs` | Eğitim işleri |
| GET | `/api/data/sources` | Veri adaptörleri |

Anonim Swagger/OpenAPI rotaları kapalıdır. `/api/auth/verify` korumalı giriş kontrolüdür.
`/api/health` dışında API isteklerinde `Authorization: Bearer <token>` gerekir.
`/api/data/observations` gözlem kaynaklarının yapılandırma durumunu bildirir.
Binance ve Solana gözlem uçları varsayılan olarak kapalı, emir yürütmeden bağımsızdır.

## Güvenlik kuralları

* Gerçek emir gönderimi yasaktır. `ALODBE_LIVE_TRADING=true` verilirse backend başlamaz;
  `mode: "live"` içeren emir 403 döner.
* Ücretli API kullanılmaz. Hyperliquid eklenmez.
* API anahtarları/şifreler yalnızca git'e girmeyen `.env` dosyasında tutulur.
* ALODBE 2.0 kendi `var/alodbe.db` dosyasına yazar; isteğe bağlı yerel V131 arşivini salt okunur kullanır. Eski veritabanlarına yazmaz.
* Geçmiş veri aktarımı ve piyasa ayrımı: [V131 arşiv rehberi](docs/V131_HISTORY.md).

Ayrıntılı mimari: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).
