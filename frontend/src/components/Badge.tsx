const TONES: Record<string, string> = {
  ok: "ok",
  ready: "ok",
  open: "ok",
  fail: "bad",
  degraded: "bad",
  closed: "muted",
  not_installed: "muted",
  installed_adapter_pending: "warn",
  no_data_source: "warn",
  not_configured: "warn",
  not_connected: "muted",
  health_reachable: "ok",
  health_degraded: "warn",
  disabled: "muted",
};

const LABELS: Record<string, string> = {
  ok: "OK",
  ready: "Hazır",
  open: "Seans açık",
  closed: "Seans kapalı",
  fail: "Hata",
  degraded: "Sorunlu",
  not_installed: "Kurulu değil",
  installed_adapter_pending: "Kurulu, adaptör yok",
  no_data_source: "Veri kaynağı yok",
  not_configured: "Yapılandırılmadı",
  not_connected: "Bağlı değil",
  health_reachable: "Sağlık yanıtı alındı",
  health_degraded: "Sağlık uyarısı",
  disabled: "Devre dışı",
};

export function Badge({ value }: { value: string }) {
  return <span className={`badge ${TONES[value] ?? "muted"}`}>{LABELS[value] ?? value}</span>;
}
