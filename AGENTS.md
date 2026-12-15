# AGENTS.md — ALODBE 2.0 ajan çalışma kuralları

Bu dosya, bu depoda çalışan tüm yapay zekâ kodlama ajanları için bağlayıcıdır.

## Kesin kurallar (ihlal edilemez)

1. **Gerçek emir gönderme yok.** Borsa/broker/cüzdana emir, imza veya transfer gönderen
   kod yazılmaz. Tüm emirler `PaperLedger` üzerinden ve `RiskManager` kontrolünden geçer.
   `alodbe/core/safety.py` içindeki korumalar gevşetilmez.
2. **`main` dalına dokunulmaz.** Çalışma `develop` (veya ondan açılan özellik) dalında yapılır.
3. **Hyperliquid eklenmez.** **Ücretli API kullanılmaz.**
4. **Sır yok:** API anahtarı, şifre, özel anahtar, cüzdan seed'i commit edilmez. `.env` git dışıdır.
5. **Mevcut VPS servislerine ve eski veritabanlarına dokunulmaz.** Yalnızca `var/alodbe.db`.
6. **Sahte veri üretilmez:** sahte fiyat, bakiye, işlem, AI metriği veya başarı istatistiği yok.
   Veri yoksa durum "yok/bağlı değil" olarak raporlanır.
7. **Test edilmemiş özellik tamamlanmış gösterilmez.** Entegrasyon durumu gerçeğe dayanır
   (`not_installed` / `installed_adapter_pending` / `ready`).
8. **Testler başarısızsa** hata gizlenmez, raporlanır. Test atlanmaz veya devre dışı bırakılmaz.
9. Yeni bir "AI ofisi" oluşturulmaz; mevcut ofis `alodbe/office/bridge.py` sözleşmesiyle bağlanır.
10. Bir geliştirme aşaması bittiğinde sonraki aşamaya kendiliğinden geçilmez.

## Mimari sınırlar

* `markets/` — her piyasa bağımsız motor; motorlar arasında paylaşılan değişken durum yok.
* `risk/` — tek merkezi risk kararı; motorlar risk mantığı kopyalamaz.
* `paper/` — tek defter; muhasebe `apply_fill` saf fonksiyonunda.
* `data/` — `DataSourceAdapter` arayüzü; adaptör veri uydurmaz.
* `ai/` — ağır ML paketleri opsiyonel extra; çekirdek bunları import etmez.
* Tek backend portu 8710; tek süreç, düşük kaynak.

## İş akışı

```bash
./scripts/test_all.sh   # commit öncesi zorunlu
```

* Python 3.12, `ruff` (satır 100), tip ipuçları zorunlu.
* Frontend: TypeScript strict, `npm run typecheck && npm test`.
* Para ve miktar hesapları `Decimal` ile yapılır, `float` kullanılmaz.
* Yeni şema değişikliği = `core/db.py` içinde yeni migration sürümü (eskisi düzenlenmez,
  yayınlanmış bir sürüm varsa).
