# ALODBE V2.0.028 ilerleme kaydı

Çalışma dalı `feature/v2.0.027-final-ultimate-terminal`. Başlangıç commit’i `7bb7f4c`. Bu baş V2.0.025 Market Data Recovery dalını içeriyor. Uzak dala eklenen `7adced5` ve `2c0f2ce` grafik keşfi ve resmi haber çalışmaları birleştirildi. V2.0.025 Market Terminals’ın ayrışan `frontend/src/components/MarketsPanel.tsx` farkları mevcut final terminaldeki karşılıklarıyla incelendi.

| Checkpoint | Teslim |
|---|---|
| `c7a6009` | `backend/alodbe/data/equity_sync.py` üzerinden izinli, incremental, seans uyumlu hisse geçmişi güncellemesi. |
| `1216a51` | `backend/alodbe/auto/delayed_equity.py`, `backend/alodbe/data/delayed_equity.py`, `backend/alodbe/paper/ledger.py` ve terminalde nedensel gecikmeli Paper yürütmesi. |
| `5c44b54` | `backend/alodbe/markets/bealod_scanner.py`, `backend/alodbe/markets/bealod_paper.py` ve `backend/alodbe/data/jupiter_quotes.py` üzerinden sıralama, havuz kimliği, açık pozisyon mutabakatı ve giriş kontrolleri. |
| `90dc1a9` | `backend/alodbe/ai/integrations/supervised_adapters.py`, `backend/alodbe/ai/artifact_review.py` ve `backend/alodbe/ai/promotion.py` üzerinden CPU eğitimi, artefakt çıkarımı ve ekonomik kabul. |

Üretim aktivasyonu yapılmadı. Cloud ortamında `C:\ALODBE-Development`, üretim defteri ve `C:\ALODBE-2.0\var\history\v131.sqlite3` erişilebilir değildi. VPS’ye özgü değişiklikler ve araştırma dosyaları GitHub ile karşılaştırılamadı. Gerçek kaynak izinleri, üretim veri kapsamı ve altı motorun çalışan VPS üzerindeki durumu ayrıca doğrulanmalı.

Paket, kaynak ve geri alma ayrıntıları [Windows güncelleme belgesinde](docs/PANEL_WINDOWS_UPDATE.md) yer alır. Bu kayıt V2.0.028’in ilerleme durumudur. Üretim kabulü için veri kaynakları, Windows kurulumu ve mevcut VPS çalışmaları kontrol edilmelidir.


## VPS’de devralınacak işler

- `C:\ALODBE-Development` içindeki yerel commit ve değiştirilmiş dosyalar, GitHub final dalı ile karşılaştırılmalı. Açık pozisyonlar ve hesaplar için kurulu sürümün makbuzu ve üretim veritabanı kimliği doğrulanmalı.
- V131 arşivi salt okunur incelenmeli. Kapsam, piyasa ve zaman dilimi başına doğrudan SQLite üzerinden raporlanmalı.
- Dört hisse marketi ve BEALOD yalnız onaylı sağlayıcılar ve sınırlı Pilot Paper evreniyle kabul edilmeli. Binance’in gerçek VPS çalışma durumu kontrol edilmeli.
- `backend/alodbe/data/news_snapshot.py` ve `backend/alodbe/data/official_news.py` haber ve kural tabanlı olay sınıflandırması içerir. FinBERT, sentiment momentum, şirket finansalları, sektör analizi, piyasa genişliği ve volatilite rejimleri tamamlanmadı. İncelenen ProsusAI/finbert ağırlıklarının model kartı CC BY-NC-SA 4.0 bildirir. Üretim kullanım izni doğrulanmadı.
- `backend/alodbe/ai/artifact_review.py` eğitim veri kümesindeki ayrık test döneminde araştırma çıkarımı yapar. VPS’nin gerçek geçmişinde model uygunluğu, çoklu walk-forward portföy değerlendirmesi, canlı drift ve sürüş zinciri ölçümü bekliyor. Üretim terfisi yapılmadı.
