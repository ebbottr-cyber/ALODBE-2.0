# CLAUDE.md

Claude Code için proje rehberi. Bağlayıcı kurallar **AGENTS.md** içindedir; önce onu oku.

## Proje

ALODBE 2.0: çoklu piyasa, AI destekli trading terminali. Şu an **yalnızca paper trading**.
Aşama: FOUNDATION V2.0.001 (bkz. PROJECT_PLAN.md).

## Komutlar

```bash
.venv/bin/pip install -e "backend[dev]"          # kurulum
.venv/bin/python -m alodbe                        # backend :8710
cd backend && ../.venv/bin/python -m pytest       # backend testleri
.venv/bin/ruff check backend && .venv/bin/ruff format --check backend
cd frontend && npm ci && npm run typecheck && npm test && npm run build
./scripts/test_all.sh                             # hepsi
```

## Kod haritası

* `backend/alodbe/main.py` — FastAPI fabrikası, SPA servis.
* `backend/alodbe/services.py` — bağımlılık kablolaması (`build_services`).
* `backend/alodbe/core/` — `db.py` (SQLite WAL, migrations), `safety.py`, `clock.py`.
* `backend/alodbe/markets/` — `base.py` sözleşme, 6 motor, `registry.py`.
* `backend/alodbe/risk/` — `RiskLimits`, `RiskManager.check`.
* `backend/alodbe/paper/ledger.py` — paper defter.
* `backend/alodbe/data/` — adaptör arayüzü, CSV adaptörü.
* `backend/alodbe/ai/` — entegrasyon sözleşmeleri, katalog, model/eğitim servisleri.
* `backend/alodbe/office/bridge.py` — mevcut AI ofis için bağlantı sözleşmesi.
* `backend/tests/` — pytest. `FixedClock` ile zamana bağlı testler deterministiktir.
* `frontend/src/` — React PWA.

## Dikkat

* Zaman: her zaman timezone-aware UTC; `Clock` enjekte et, `datetime.now()` çağırma.
* Para: `Decimal`, SQLite'ta TEXT olarak saklanır.
* AI entegrasyonu "hazır" gösterilecekse gerçek adaptör + test zorunlu (`adapter_implemented=True`).
* Gerçek emir, ücretli API, Hyperliquid, sır commit'i: yasak.
