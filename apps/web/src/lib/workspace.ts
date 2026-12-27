import type { NumericValue } from "./types";

const WORKSPACE_STORAGE_KEY = "alira_workspace_id";
const ACTIVE_RUN_STORAGE_KEY = "alira_active_run_id";
const WORKSPACE_ID_PATTERN = /^[A-Za-z0-9._-]{1,64}$/;

function generateSafeUuid(): string {
  if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
    return crypto.randomUUID();
  }
  const bytes = new Uint8Array(16);
  if (typeof crypto !== "undefined" && typeof crypto.getRandomValues === "function") {
    crypto.getRandomValues(bytes);
  } else {
    for (let i = 0; i < bytes.length; i += 1) {
      bytes[i] = Math.floor(Math.random() * 256);
    }
  }
  bytes[6] = ((bytes[6] ?? 0) & 0x0f) | 0x40;
  bytes[8] = ((bytes[8] ?? 0) & 0x3f) | 0x80;
  const hex = Array.from(bytes, (b) => b.toString(16).padStart(2, "0"));
  return `${hex.slice(0, 4).join("")}-${hex.slice(4, 6).join("")}-${hex.slice(6, 8).join("")}-${hex.slice(8, 10).join("")}-${hex.slice(10, 16).join("")}`;
}

export function getOrCreateWorkspaceId(): string {
  if (typeof window === "undefined") {
    return "public-sandbox";
  }
  try {
    const existing = window.localStorage.getItem(WORKSPACE_STORAGE_KEY);
    if (existing && WORKSPACE_ID_PATTERN.test(existing)) {
      return existing;
    }
    const created = `ws-${generateSafeUuid().slice(0, 24)}`;
    window.localStorage.setItem(WORKSPACE_STORAGE_KEY, created);
    return created;
  } catch {
    return `ws-${generateSafeUuid().slice(0, 24)}`;
  }
}

export function getSavedActiveRunId(): string | null {
  if (typeof window === "undefined") {
    return null;
  }
  try {
    const saved = window.localStorage.getItem(ACTIVE_RUN_STORAGE_KEY);
    return saved && saved.trim().length > 0 ? saved.trim() : null;
  } catch {
    return null;
  }
}

export function saveActiveRunId(id: string | null): void {
  if (typeof window === "undefined") {
    return;
  }
  try {
    if (id && id.trim().length > 0) {
      window.localStorage.setItem(ACTIVE_RUN_STORAGE_KEY, id.trim());
    } else {
      window.localStorage.removeItem(ACTIVE_RUN_STORAGE_KEY);
    }
  } catch {
    // Ignore storage quota or private-mode restrictions.
  }
}

/**
 * Deterministic per decision attempt so double-clicking Approve/Reject or
 * retrying after a transient network drop safely reuses the identical key.
 */
export function createIdempotencyKey(
  runId: string,
  decision: string,
  optionId?: string
): string {
  const cleanRun = runId.trim().replace(/[^A-Za-z0-9_-]/g, "").slice(0, 48);
  const cleanDecision = decision.trim().toLowerCase().replace(/[^a-z0-9_-]/g, "");
  const cleanOption = (optionId ?? "none")
    .trim()
    .toLowerCase()
    .replace(/[^a-z0-9_-]/g, "")
    .slice(0, 32);
  return `alira-${cleanRun}-${cleanDecision}-${cleanOption}`.slice(0, 128);
}

export function toNumber(value: NumericValue | null | undefined, fallback = 0): number {
  if (value === null || value === undefined || value === "") {
    return fallback;
  }
  const parsed = typeof value === "number" ? value : Number(value);
  return Number.isFinite(parsed) ? parsed : fallback;
}

const idrFormatter = new Intl.NumberFormat("id-ID", {
  style: "currency",
  currency: "IDR",
  minimumFractionDigits: 0,
  maximumFractionDigits: 0,
});

const compactFormatter = new Intl.NumberFormat("id-ID", {
  minimumFractionDigits: 0,
  maximumFractionDigits: 1,
});

export function formatIdr(value: NumericValue | null | undefined): string {
  return idrFormatter.format(Math.round(toNumber(value, 0)));
}

export function formatIdrCompact(value: NumericValue | null | undefined): string {
  const num = toNumber(value, 0);
  const sign = num < 0 ? "-" : "";
  const abs = Math.abs(num);
  if (abs >= 1_000_000_000) {
    return `${sign}Rp ${compactFormatter.format(abs / 1_000_000_000)} M`;
  }
  if (abs >= 1_000_000) {
    return `${sign}Rp ${compactFormatter.format(abs / 1_000_000)} jt`;
  }
  if (abs >= 1_000) {
    return `${sign}Rp ${Math.round(abs / 1_000)} rb`;
  }
  return formatIdr(num);
}

export function formatMinutes(value: NumericValue | null | undefined): string {
  const mins = toNumber(value, 0);
  const rounded = Math.round(mins);
  if (rounded >= 60) {
    const hrs = Math.floor(rounded / 60);
    const rem = rounded % 60;
    return rem === 0 ? `${hrs} jam` : `${hrs} j ${rem} mnt`;
  }
  return `${rounded} mnt`;
}

export function formatTempC(value: NumericValue | null | undefined): string {
  if (value === null || value === undefined || value === "") {
    return "—";
  }
  const num = toNumber(value, 0);
  const formatted = num.toFixed(1).replace(/\.0$/, ".0");
  return `${formatted}°C`;
}

export function formatKm(value: NumericValue | null | undefined): string {
  const num = toNumber(value, 0);
  return `${num.toFixed(1)} km`;
}

export function formatWeightKg(value: NumericValue | null | undefined): string {
  const num = toNumber(value, 0);
  return `${Math.round(num)} kg`;
}

export function translateWeatherCondition(label: string | undefined): string {
  if (!label) return "Berawan";
  const key = label.trim().toLowerCase();
  const map: Record<string, string> = {
    "clear sky": "Cerah",
    "mainly clear": "Cerah Berawan",
    "partly cloudy": "Berawan Sebagian",
    overcast: "Mendung",
    fog: "Berkabut",
    "depositing rime fog": "Kabut Tebal",
    "light drizzle": "Gerimis Ringan",
    "moderate drizzle": "Gerimis Sedang",
    "dense drizzle": "Gerimis Lebat",
    "slight rain": "Hujan Ringan",
    "moderate rain": "Hujan Sedang",
    "heavy rain": "Hujan Lebat",
    "slight rain showers": "Hujan Lokal Ringan",
    "moderate rain showers": "Hujan Lokal Sedang",
    "violent rain showers": "Hujan Sangat Lebat",
    thunderstorm: "Badai Petir",
    "thunderstorm with slight hail": "Badai Petir & Es Ringan",
    "thunderstorm with heavy hail": "Badai Petir & Es Lebat",
    "cloudy / variable": "Berawan / Berubah",
  };
  return map[key] ?? label;
}

export function strategyTypeLabel(strategyType: string | undefined): string {
  switch (strategyType) {
    case "SPLIT_LOAD_RESCUE":
      return "Split-Load Rescue";
    case "COLD_HUB_EMERGENCY_STAGING":
      return "Staging Darurat Cold-Hub";
    case "COLD_HUB_STAGING":
      return "Staging Cold-Hub";
    case "PARTIAL_PRIORITY_SALVAGE":
      return "Prioritas + Staging";
    case "IN_ROUTE_SURGE_ABSORPTION":
      return "Sisip Rute Aktif";
    case "DEDICATED_HUB_RESERVE":
      return "Cadangan Khusus Hub";
    default:
      return strategyType ?? "Rencana Penyelamatan";
  }
}

export function shortHash(hash: string | null | undefined): string {
  if (!hash) return "—";
  if (hash.length <= 16) return hash;
  return `${hash.slice(0, 8)}…${hash.slice(-8)}`;
}
