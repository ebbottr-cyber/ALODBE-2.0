# ALODBE 2.0

Çoklu piyasa, yapay zekâ destekli, profesyonel trading terminali. Sıfırdan yazılmıştır;
eski Cyberbot kodu kullanılmaz.

> **Durum: FOUNDATION V2.0.001** — temel altyapı. Sistem **yalnızca paper trading**
> yapar; gerçek emir gönderen hiçbir kod yolu yoktur.

## Neler var (bu sürümde gerçekten çalışan)

| Alan | Durum |
|---|---|
| FastAPI backend, tek port **8710** | Çalışıyor, testli |
| SQLite WAL + sürümlü şema göçleri | Çalışıyor, testli |
| 6 bağımsız piyasa motoru sözleşmesi (Binance Futures, BEALOD Solana, BIST, NASDAQ, NYSE, XETRA) | Kurallar, seanslar, sembol doğrulama testli |
| Merkezi risk yöneticisi + global kill switch | Testli |
| Paper trading defteri (nakit, pozisyon, gerçekleşen K/Z, komisyon) | Testli |
| Veri kaynağı ortak arayüzü + yerel CSV adaptörü | Testli |
| AI Academy: 7 entegrasyon sözleşmesi, model kayıt, eğitim işi servisi | Altyapı testli; **hiçbir ML adaptörü henüz uygulanmadı** |
| Sistem sağlık API'si | Testli |
| React + TypeScript + Vite PWA arayüzü | Derleniyor, testli |

Binance USD-M için seçilen strateji mevcut ETRE_LEVERAGED_TREND paper motorudur.
FreqAI kaldırıldı; ETRE worker bağlantısı ve doğrulaması henüz tamamlanmadı.

Neyin **olmadığı** için bkz. [PROJECT_PLAN.md](PROJECT_PLAN.md) → "Bilinen eksikler".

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
| POST | `/api/risk/kill-switch` | Global kill switch |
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
