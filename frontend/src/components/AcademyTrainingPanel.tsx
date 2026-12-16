import { useState, type FormEvent } from "react";
import { api } from "../api/client";
import type { AIIntegration, AcademyJob, ArtifactEvaluation, EconomicTest, ResearchArtifact } from "../api/types";
import { useApi } from "../api/useApi";
import { Badge } from "./Badge";

const EQUITIES = ["bist", "nasdaq", "nyse", "xetra"];
const TRAINING_ALGORITHMS = ["lightgbm", "xgboost", "river", "qlib", "pytorch", "rl"];

function pct(value: number) {
  return new Intl.NumberFormat("tr-TR", { maximumFractionDigits: 2 }).format(value * 100);
}

function EconomicSummary({ result }: { result: EconomicTest }) {
  return <dl>
    <dt>Maliyet sonrası test getirisi</dt><dd>%{pct(result.model.net_return)}</dd>
    <dt>Referans getirisi</dt><dd>%{pct(result.baseline.net_return)}</dd>
    <dt>İki kat maliyetle getiri</dt><dd>%{pct(result.double_cost.net_return)}</dd>
    <dt>Azami düşüş</dt><dd>%{pct(result.model.max_drawdown)}</dd>
    <dt>İşlem sayısı</dt><dd>{result.model.trades}</dd>
    <dt>Sharpe / Sortino</dt><dd>{result.model.sharpe?.toFixed(2) ?? "—"} / {result.model.sortino?.toFixed(2) ?? "—"}</dd>
    <dt>Kâr faktörü</dt><dd>{result.model.profit_factor?.toFixed(2) ?? "—"}</dd>
    <dt>İşlem başına beklenen getiri</dt><dd>{result.model.expectancy == null ? "—" : `%${pct(result.model.expectancy)}`}</dd>
  </dl>;
}

function JobResult({ job, jobs }: { job: AcademyJob; jobs: AcademyJob[] }) {
  const [artifact, setArtifact] = useState<ResearchArtifact | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const metrics = job.metrics;
  const [comparison, setComparison] = useState("");
  const [evaluation, setEvaluation] = useState<ArtifactEvaluation | null>(null);
  const tree = (item: AcademyJob) => ["lightgbm", "xgboost"].includes(item.metrics?.algorithm ?? "");
  const choices = tree(job) && metrics?.calibration && metrics.dataset_sha256
    ? jobs.filter(item => item.id !== job.id && item.metrics?.artifact_persisted &&
      item.metrics?.dataset_sha256 === metrics.dataset_sha256 && item.metrics?.calibration && tree(item))
    : [];

  async function runEvaluation() {
    setBusy(true);
    setEvaluation(null);
    setError(null);
    try {
      setEvaluation(await api.evaluateArtifact(job.id, Number(comparison) || undefined));
    } catch {
      setError("Çıkarım çalıştırılamadı. Veri kaynağı, model kaydı ve sistem kaynaklarını kontrol edin.");
    } finally {
      setBusy(false);
    }
  }


  async function verify() {
    setBusy(true);
    setArtifact(null);
    setError(null);
    try {
      setArtifact(await api.researchArtifact(job.id));
    } catch (err) {
      setError(err instanceof Error ? err.message : "Bütünlük denetimi başarısız.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <article className="card">
      <h3>Görev #{job.id} · {job.dataset.symbol}</h3>
      <p>Model #{job.model_id} · <Badge value={job.status} /></p>
      <p className="hint">{job.dataset.adapter_id} · {job.dataset.timeframe}</p>
      {job.error && <p className="error">{job.error}</p>}
      {metrics?.test && metrics.validation && (
        <dl>
          <dt>Eğitim örneği</dt><dd>{metrics.train_rows ?? "—"}</dd>
          <dt>Doğrulama doğruluğu</dt><dd>%{pct(metrics.validation.accuracy)}</dd>
          <dt>Test doğruluğu</dt><dd>%{pct(metrics.test.accuracy)}</dd>
          <dt>Test çoğunluk referansı</dt><dd>%{pct(metrics.test.majority_accuracy)}</dd>
          <dt>Dengeli doğruluk</dt><dd>%{pct(metrics.test.balanced_accuracy)}</dd>
          <dt>Brier kaybı</dt><dd>{metrics.test.brier_loss.toFixed(4)}</dd>
          {metrics.algorithm === "qlib" && <><dt>Skor türü</dt><dd>0–1 aralığına sınırlanmış doğrusal skor; kalibre olasılık değil</dd></>}
          <dt>Referans karşılaştırması</dt><dd>{metrics.baseline_gate ?? "—"}</dd>
        </dl>
      )}
      {metrics?.economic && <>
        <p>Ekonomik kabul ölçütleri · {metrics.economic_gate === "PASS" ? "Karşılandı" : "Karşılanmadı"}</p>
        <EconomicSummary result={metrics.economic.test} />
      </>}
      {metrics?.calibration && <p>Kalibrasyon örneği · {metrics.calibration.rows}</p>}
      {metrics?.worker && <p>Eğitim · {metrics.worker.elapsed_seconds.toFixed(1)} sn · {metrics.worker.peak_rss_mib ?? "—"} MiB</p>}
      {metrics?.prequential_test && <p>Gecikmeli etiket · {metrics.prequential_test.applied_delayed_labels} · Sapma uyarısı · {metrics.prequential_test.drift_events.length}</p>}
      {metrics?.feature_importance && <details>
        <summary>Özellik önemi</summary>
        <ul>{Object.entries(metrics.feature_importance).sort((a, b) => b[1] - a[1])
          .map(([feature, value]) => <li key={feature}>{feature} · {value.toFixed(3)}</li>)}</ul>
      </details>}
      {metrics?.portfolio_test && metrics.portfolio_validation && (
        <dl>
          <dt>Eğitim adımı</dt><dd>{metrics.training_steps}</dd>
          <dt>Doğrulama simülasyon getirisi</dt><dd>%{metrics.portfolio_validation.return_pct.toFixed(2)}</dd>
          <dt>Test simülasyon getirisi</dt><dd>%{metrics.portfolio_test.return_pct.toFixed(2)}</dd>
          <dt>Test long referansı</dt><dd>%{metrics.portfolio_test.long_reference_return_pct.toFixed(2)}</dd>
          <dt>Test nakit referansı</dt><dd>%0</dd>
          <dt>Test azami düşüş</dt><dd>%{metrics.portfolio_test.max_drawdown_pct.toFixed(2)}</dd>
          <dt>Simülasyon işlem sayısı</dt><dd>{metrics.portfolio_test.trades}</dd>
          <dt>Referans karşılaştırması</dt><dd>{metrics.baseline_gate}</dd>
          <dt>Maliyet varsayımı</dt><dd>10 bp komisyon, 20 bp kayma</dd>
          <dt>Modelleme</dt><dd>Tam sermaye, kesirli long/nakit; kapanış değerlemesi</dd>
        </dl>
      )}
      {metrics?.artifact_persisted && (
        <>
          <button type="button" disabled={busy} onClick={verify}>Model kaydını doğrula</button>
          {choices.length > 0 && <label>Karşılaştırılacak model
            <select value={comparison} onChange={event => setComparison(event.target.value)}>
              <option value="">Bu modeli değerlendir</option>
              {choices.map(item => <option key={item.id} value={item.id}>{item.metrics?.algorithm} · Görev {item.id}</option>)}
            </select>
          </label>}
          {metrics.dataset_sha256 && <button type="button" disabled={busy} onClick={() => void runEvaluation()}>
            Test çıkarımını çalıştır
          </button>}
          {evaluation && <div role="status">
            <p>{evaluation.test_rows} test örneğinde çıkarım tamamlandı.</p>
            {evaluation.artifacts.map(item => item.economic_test && <section key={item.job_id}>
              <h4>Görev {item.job_id}</h4>
              <EconomicSummary result={item.economic_test} />
            </section>)}
            {evaluation.ensemble && <section><h4>Birleşik model</h4><EconomicSummary result={evaluation.ensemble.economic_test} /></section>}
          </div>}
          {artifact && <p>Bütünlük: {artifact.integrity_verified ? "Doğrulandı" : "Geçersiz"} · {artifact.byte_count} bayt</p>}
          {error && <p role="alert" className="error">{error}</p>}
        </>
      )}
      <p className="hint">Araştırma sonucu; işlem yetkisi yok.</p>
    </article>
  );
}

export function AcademyTrainingPanel({ integrations }: { integrations: AIIntegration[] }) {
  const models = useApi(api.models, 10000);
  const jobs = useApi(api.trainingJobs, 5000);
  const sources = useApi(api.dataSources, 60000);
  const available = integrations.filter((i) => TRAINING_ALGORITHMS.includes(i.id) && i.status === "ready" && i.capabilities.includes("train"));
  const [name, setName] = useState("");
  const [market, setMarket] = useState("bist");
  const [algorithm, setAlgorithm] = useState("");
  const [modelId, setModelId] = useState("");
  const [adapter, setAdapter] = useState("");
  const [symbol, setSymbol] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const selectedAlgorithm = available.some((i) => i.id === algorithm) ? algorithm : (available[0]?.id ?? "");
  const eligible = (models.data ?? []).filter((m) =>
    m.market_id !== null && EQUITIES.includes(m.market_id) && available.some((i) => i.id === m.integration) && m.status !== "archived");
  const selected = eligible.find((m) => String(m.id) === modelId);
  const local = (sources.data ?? []).filter((s) =>
    selected && selected.market_id && s.markets.includes(selected.market_id) && !s.requires_network && s.state === "ready");
  const selectedAdapter = local.some((s) => s.id === adapter) ? adapter : (local[0]?.id ?? "");
  const active = (jobs.data ?? []).some((j) => j.status === "queued" || j.status === "running");

  function resetMessages() {
    setError(null);
    setNotice(null);
  }

  async function register(event: FormEvent) {
    event.preventDefault();
    if (busy || !selectedAlgorithm) return;
    setBusy(true);
    resetMessages();
    try {
      const model = await api.registerModel({ name: name.trim(), integration: selectedAlgorithm, market_id: market });
      setModelId(String(model.id));
      setAdapter("");
      setSymbol("");
      setNotice("Model sürümü kaydedildi. Eğitim henüz başlamadı.");
      models.reload();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Model kaydı başarısız.");
    } finally {
      setBusy(false);
    }
  }

  async function train(event: FormEvent) {
    event.preventDefault();
    if (busy || active || !selected || !selectedAdapter || jobs.error || models.error || sources.error) return;
    setBusy(true);
    resetMessages();
    try {
      const job = await api.trainModel(selected.id, { adapter_id: selectedAdapter, symbol: symbol.trim(), timeframe: "1d" });
      setNotice(`Eğitim görevi #${job.id} oluşturuldu. Sonuç, görev listesinde gösterilir.`);
      jobs.reload();
      models.reload();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Eğitim başlatılamadı.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <section>
      <h2>Eğitim yönetimi</h2>
      <p className="hint">Yalnızca yerel günlük hisse verisi. Eğitim tek görevle sınırlı; gerçek emir ve model aktivasyonu yok.</p>
      {[models.error, jobs.error, sources.error].filter(Boolean).map((message, i) => <p key={i} className="error">{message}</p>)}
      {error && <p role="alert" className="error">{error}</p>}
      {notice && <p role="status">{notice}</p>}
      {!available.length ? <p>Kurulu ve eğitim adaptörü hazır eğitim kütüphanesi bulunmuyor.</p> : (
        <>
          <form className="card form" onSubmit={register}>
            <h3>Yeni model sürümü</h3>
            <label>Model adı<input required maxLength={120} value={name} disabled={busy} onChange={(e) => setName(e.target.value)} /></label>
            <label>Algoritma<select value={selectedAlgorithm} disabled={busy} onChange={(e) => setAlgorithm(e.target.value)}>
              {available.map((i) => <option key={i.id} value={i.id}>{i.name}</option>)}
            </select></label>
            <label>Eğitim piyasası<select value={market} disabled={busy} onChange={(e) => setMarket(e.target.value)}>
              {EQUITIES.map((m) => <option key={m} value={m}>{m.toUpperCase()}</option>)}
            </select></label>
            <button type="submit" disabled={busy || !name.trim()}>Model sürümü oluştur</button>
          </form>
          <form className="card form" onSubmit={train}>
            <h3>Geçmiş veri eğitimi</h3>
            <label>Eğitilecek model<select required value={selected?.id ?? ""} disabled={busy} onChange={(e) => { setModelId(e.target.value); setAdapter(""); setSymbol(""); }}>
              <option value="">Model seç</option>
              {eligible.map((m) => <option key={m.id} value={m.id}>{m.name} v{m.version} · {m.market_id} · {m.integration}</option>)}
            </select></label>
            <label>Eğitim veri kaynağı<select required value={selectedAdapter} disabled={busy} onChange={(e) => setAdapter(e.target.value)}>
              {!local.length && <option value="">Hazır yerel kaynak yok</option>}
              {local.map((s) => <option key={s.id} value={s.id}>{s.id}</option>)}
            </select></label>
            <label>Eğitim enstrümanı<input required maxLength={200} value={symbol} disabled={busy} onChange={(e) => setSymbol(e.target.value)} /></label>
            <p className="hint">En az 261, en fazla 10.000 kapanmış günlük mum; %60/%20/%20 tarih sıralı ayrım.</p>
            <button type="submit" disabled={busy || active || !selected || !selectedAdapter || !symbol.trim() || !jobs.data || Boolean(jobs.error || models.error || sources.error)}>Araştırma eğitimini başlat</button>
            {active && <p>Bir eğitim görevi devam ediyor.</p>}
          </form>
        </>
      )}
      <h3>Kayıtlı modeller</h3>
      {models.data?.length === 0 && <p>Henüz model kaydı yok.</p>}
      {models.data?.map((m) => <p key={m.id}>#{m.id} · {m.name} v{m.version} · {m.integration} · {m.market_id ?? "Piyasa yok"} · {m.status}</p>)}
      <h3>Eğitim geçmişi</h3>
      {jobs.data?.length === 0 && <p>Henüz eğitim görevi yok.</p>}
      {(jobs.data ?? []).slice(0, 20).map((job) => <JobResult key={job.id} job={job} jobs={jobs.data ?? []} />)}
      {(jobs.data?.length ?? 0) > 20 && <p className="hint">Son 20 görev gösteriliyor.</p>}
    </section>
  );
}
