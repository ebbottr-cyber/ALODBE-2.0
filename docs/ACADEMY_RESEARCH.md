# Akademi araştırması ve çıkarım

LightGBM ve XGBoost günlük yön modellerini tek CPU iş parçacığıyla eğitir. Kalibrasyon, eğitim döneminin kronolojik ve ayrık son bölümünde yapılır. Sonraki doğrulama ve test bölümleri model eğitimi veya kalibrasyon için kullanılmaz. İki model için özellik önemleri ve test Brier kaybı kayda girer. XGBoost ayrı araştırma bağımlılığıdır. Windows x64 Python 3.12 için doğrulanmış wheel hash’leri `backend/requirements/windows-py312-xgboost.lock` dosyasındadır. Mevcut Windows paketinin tam ve derleme bağımlılık kilitleri aynı kalır.

River sabit modelin test sonuçlarına ek olarak, geçmişte gecikmeli etiketlerle ilerleyen bir ADWIN deneyi raporlar. Bu deney üretimde model güncellemez. PyTorch eğitim içi ayrık doğrulama döneminde erken durdurma yapar ve en düşük doğrulama kaybındaki ağırlıkları saklar. Qlib, PPO, VectorBT ve NautilusTrader mevcut araştırma yollarını kullanır.

Akademi’nin test çıkarımı kayıtlı artefaktın SHA-256 bütünlüğünü ve eğitimde kullanılan veri aralığının kimliğini tekrar doğrular. İki kalibre ağaç modeli aynı veri kümesini kullandığında eşit ağırlıklı birleşik sonuç karşılaştırılabilir. Çıkarım RAM denetiminden geçen izole bir CPU sürecinde çalışır. İşlem motoruna emir, pozisyon büyüklüğü veya risk kuralı göndermez.

Ekonomik kontrol, sinyali takiben bir sonraki seansın açılışından kapanışına long veya nakit senaryosu kullanır. Piyasa başına maliyet, iki kat maliyet stresi, net getiri, düşüş, Sharpe, Sortino, kâr faktörü, beklenti ve asgari işlem örneklemi raporlanır. Tek sembollü senaryo bir portföy walk-forward testi değildir. Yeni terfiler için istatistiksel ve ekonomik kabul koşulları birlikte aranır. Mevcut model artefaktları araştırma geçmişi olarak korunur.
