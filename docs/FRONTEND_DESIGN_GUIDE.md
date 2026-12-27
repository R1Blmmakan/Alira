# Alira — Panduan Frontend, Batas File & Arahan Design Style

Dokumen ini adalah panduan kerja untuk tim frontend/UI-UX **Alira** (Tech League 2026 — GDGoC IPB).  
Tujuannya sederhana: **kamu bebas merombak layout, estetika, tipografi, dan pengalaman visual** supaya tampil setara produk operasi kelas industri — **tanpa merusak engine AI agent, SSE streaming, MapLibre routing, HITL idempotency, atau SHA-256 audit yang sudah lulus 130 automated tests.**

---

## 1. Zona File: Mana yang BOLEH vs. TIDAK BOLEH Disentuh

### 🔴 ZONA MERAH — DILARANG DISENTUH
Menyentuh file di bawah ini berisiko memutus kontrak API, menyebabkan race condition SSE, atau menggagalkan transaksi database/HITL.

| Path | Alasan Tidak Boleh Diubah |
|---|---|
| `apps/api/**` | Seluruh backend FastAPI, 8 tabel DB, kalkulasi `Decimal`, multi-provider LLM failover, PDF manifest, dan SHA-256 audit chain. |
| `apps/web/src/lib/types.ts` | Kontrak TypeScript 1:1 dengan schema Pydantic backend (`StateResponse`, `AgentRunResponse`, `RescueOption`, `WeatherSnapshot`, dll.). |
| `apps/web/src/lib/api.ts` | Klien HTTP + SSE `EventSource` (`?workspace_id=` fallback, parsing `Retry-After`, `409 Conflict`, URL manifest PDF). |
| `apps/web/src/lib/workspace.ts` | Generator/persister `alira_workspace_id`, `alira_active_run_id`, dan deterministic `idempotency_key` di `localStorage`. |
| `apps/web/src/app/page.tsx` **(baris `1–679`)** | State orchestration, `epochRef` & per-action sequence guards (`loadSeqRef`, `analyzeSeqRef`, `resolveSeqRef`, `resetSeqRef`), SSE lifecycle, dan recovery saat browser di-refresh. |

---

### 🟡 ZONA KUNING — HATI-HATI (Ubah Styling / JSX Saja, JANGAN Ubah Logic)

| Path | Boleh Diubah | Jangan Diubah |
|---|---|---|
| `apps/web/src/app/page.tsx` **(baris `680–806`)** | Struktur grid layout, lebar kolom desktop (`lg:w-[...]`), tinggi peta, wrapper responsive, loading screen, error banner. | Props yang dikirim ke tiap komponen dan seluruh fungsi handler (`handleTriggerScenario`, `handleResolveHitl`, `handleMapClick`, dll.). |
| `apps/web/src/components/CorridorMap.tsx` | Warna & bentuk marker HTML (`createFleetMarkerEl`, `createHandoffMarkerEl`, `createPinMarkerEl`), legend peta, floating HUD overlay di atas peta, tombol pick-coordinate overlay, warna garis rute. | Pemisahan `useEffect` marker DOM vs. GeoJSON route source (kalau digabung, hover Plan A/B akan membuat marker kedip-kedip), koordinat `[lng, lat]`, dan `fitBounds` logic. |
| `apps/web/src/components/TopHeader.tsx` | Tinggi header, tata letak tombol, gaya badge cuaca/audit/provider, styling modal `Audit SHA-256` & konfirmasi `Reset Demo`. | Logika `parseWeather()` (terutama pembacaan `hazard_overlay_active` & `effective_speed_multiplier`), `openAuditSignal` effect, dan tombol `onResetDemo` / `onVerifyAudit`. |

---

### 🟢 ZONA HIJAU — BEBAS DIREDESIGN & DIPOLES

| Path | Fokus Tanggung Jawab |
|---|---|
| `apps/web/src/app/layout.tsx` | Font Google (`Plus Jakarta Sans` / `Space Grotesk` + `JetBrains Mono`), metadata, tema root `<body>`. |
| `apps/web/src/app/globals.css` | Token warna `@theme`, elevasi surface, scrollbar, animasi pulse/slide-up halus, styling popup & kontrol MapLibre. |
| `apps/web/src/components/ScenarioBar.tsx` | Bar 3 skenario 1-klik desktop, tombol CTA mobile, modal `Lapor Insiden Bebas` (form & chip preset). |
| `apps/web/src/components/FleetSidebar.tsx` | Panel kiri daftar 6 armada, indikator suhu termal, progress bar kapasitas `kg`, ekspansi daftar pengiriman (`shipment`). |
| `apps/web/src/components/HitlDecisionDrawer.tsx` | Kartu perbandingan Plan A vs Plan B, Hero KPI `Net Rupiah Diselamatkan`, input catatan dispatcher, tombol `Setujui & Dispatch` / `Tolak & Eskalasi`, tampilan `APPROVED_DISPATCHED` (PDF + Webhook JSON + Audit), `REJECTED_ESCALATED`, `FAILED`, dan state idle. |
| `apps/web/src/components/AgentTracePanel.tsx` | Panel kanan *Glass-Box* live SSE timeline (`PLAN`, `TOOL_CALL`, `TOOL_RESULT`, `ADAPTIVE_BRANCH`, `HITL_PAUSE`, `ERROR`), badge provider LLM, badge `Fallback Mode`, accordion JSON inspector, dan empty state. |
| `apps/web/src/components/MobileBottomSheet.tsx` | Drawer 3-tab (`Keputusan HITL` / `Otak Agen` / `Armada`) untuk layar `< 1024px` (HP voter QR Code poster). |

---

## 2. Arah Design Style: *"Tactical Cold-Chain Telemetry"*

**Konteks audiens kita ada dua:**
1. **Dewan Juri di Zoom (10 menit demo + 10 menit Q&A):** Membutuhkan angka bisnis (`Net Rupiah Diselamatkan`, `Sisa Waktu Spoilage`, `0 Telat`) dan alur peta + agen yang terbaca dalam **< 3 detik** meski terkena kompresi video Zoom.
2. **Voter Juara Favorit lewat QR Code Poster di HP:** Membuka link tanpa login, harus langsung paham produk apa ini dan bisa klik 1 tombol simulasi dalam **< 5 detik**.

**Referensi arah estetika:** **Linear × Palantir AIP × Samsara Fleet Telemetry** — bukan *dark dashboard* standar Tailwind yang penuh kotak bertumpuk, dan **bukan** gaya "AI Startup ungu/neon gradient" yang generik.

### A. Sistem Permukaan 3 Lapis (Depth Hierarchy)
Ganti permukaan datar `#111827` yang seragam di semua tempat menjadi 3 lapis kedalaman halus:

| Layer | Hex / Token | Pemakaian |
|---|---|---|
| **L0 — Deep Canvas** | `#070B14` | Background root & kanvas di bawah peta MapLibre |
| **L1 — Panel Surface** | `#0D1320` | Sidebar kiri (`FleetSidebar`), panel kanan (`AgentTracePanel`), header & scenario strip |
| **L2 — Elevated Glass Overlay** | `rgba(15, 23, 42, 0.88)` + `backdrop-blur-md` | Floating Map HUD, HITL Decision Drawer, modal Audit / Lapor Bebas, popup peta |
| **Hairline Divider** | `rgba(148, 163, 184, 0.12)` | Pemisah antar panel & baris list — **hindari border tebal `#334155` di semua kotak** |

### B. Aturan Warna `60 / 30 / 8 / 2` (Disiplin Sinyal)
Saat ini terlalu banyak badge warna-warni yang saling berebut perhatian. Terapkan disiplin ketat ini:

- **60% Obsidian & Charcoal Tenang:** L0 (`#070B14`) & L1 (`#0D1320`).
- **30% Teks Netral Kontras Tinggi:**
  - Teks primer: `#F1F5F9` (`slate-100`)
  - Teks sekunder/label telemetri: `#94A3B8` (`slate-400`) — **hindari `text-slate-500` / `#64748B` untuk teks kecil penting** karena hilang/buram saat screen-share Zoom.
- **8% Warna Sinyal (HANYA untuk status operasional aktif):**
  - **Crimson `#EF4444`:** Hanya untuk truk `DISRUPTED` (`TRK-04`), suhu kritis, rute terganggu, dan error.
  - **Amber `#F59E0B`:** Hanya untuk poligon Banjir Bekasi, badge `Overlay Hazard`, langkah `ADAPTIVE_BRANCH`, dan status menunggu persetujuan (`PAUSED_AWAITING_HITL`).
  - **Emerald `#10B981`:** Hanya untuk **1 tombol CTA utama** (`Setujui & Dispatch`), rute penyelamatan `PLAN_A`, angka `Net Rupiah Diselamatkan`, dan badge `SHA-256 Verified`.
  - **Ice Cyan `#38BDF8`:** Hanya untuk `PLAN_B` (Cold-Hub staging / Hub Reserve), titik aman Cold-Hub, dan indikator aktif `Live SSE` / LLM provider.
- **2% Kontrol Sekunder Netral:** Tombol `Reset Demo`, `Lihat Webhook JSON`, `Tolak & Eskalasi`, dan chip skenario non-aktif harus memakai gaya *ghost/outline netral* supaya tidak menyaingi CTA hijau utama.

### C. Hirarki Tipografi (3 Tier Jelas)
- **Display / Heading UI:** Ganti `Inter` di `layout.tsx` ke **`Plus Jakarta Sans`** atau **`Space Grotesk`** (`font-semibold`, `tracking-tight`) untuk judul brand, nama skenario, judul panel, dan judul kartu Plan A/B.
- **Telemetri & Angka (WAJIB `tabular-nums`):** Pertahankan **`JetBrains Mono`** + class `tabular-nums` untuk **semua** angka Rupiah, suhu `°C`, berat `kg`, jarak `km`, ETA menit, latensi `ms`, koordinat, dan hash SHA-256.
- **Skala Fokus:**
  - **Hero KPI (`22px–28px`, bold mono):** `Net Rupiah Diselamatkan` (mis. `Rp 13.988.981`) & `Sisa Waktu Spoilage`.
  - **Operational Entity (`13px–14px`, semibold):** Kode truk (`TRK-04`), `PLAN A`, nama titik handoff (`RA-KM21`), judul langkah agen.
  - **Metadata (`11px–12px`, regular):** Deskripsi pendek, badge metrik, timestamp. Hindari `text-[9px]` kecuali untuk micro-counter di tab mobile.

### D. Aturan Motion (Taktis, Bukan Dekoratif)
Hanya pertahankan 3 gerakan yang menyampaikan informasi nyata:
1. Pulse halus di pin truk `DISRUPTED` (sudah ada `.alira-pulse-ring` di `globals.css`).
2. Transisi halus `150ms–200ms ease-out` saat HITL Drawer muncul, hover kartu Plan A/B, dan ekspansi accordion JSON trace.
3. Dot pulsing tipis pada indikator `Live SSE` saat agen sedang berpikir.
- **DILARANG:** Animasi bouncing, background gradient bergerak, glow neon berlebihan, atau loading spinner palsu.

### E. Anti-Patterns yang WAJIB Dihindari
- ❌ **Card di dalam Card di dalam Card:** Ganti kotak bertumpuk di `FleetSidebar` dan `AgentTracePanel` dengan daftar list rapat berpemisah garis tipis (`divide-y divide-slate-800/70`).
- ❌ **Tema Ungu / Neon AI Generik:** Jangan tambahkan gradient ungu/pink khas template chatbot AI.
- ❌ **Landing Page / Marketing Hero di Atas Aplikasi:** Peta operasi **harus** langsung tampil di layar pertama (zero scroll di desktop).
- ❌ **Menambah Dependency Berat Tanpa Alasan:** Tetap pakai Tailwind CSS + `lucide-react` yang sudah terpasang. Jangan tambah library UI berat (MUI/AntD/Chakra).
- ❌ **Utility CSS Tidak Valid:** Ganti semua `py-0.2` yang masih tersisa di `TopHeader.tsx`, `FleetSidebar.tsx`, `AgentTracePanel.tsx`, dan `MobileBottomSheet.tsx` menjadi `py-0.5`.

### F. Kesatuan Visual Web App ↔ Poster 4:5 & Pitch Deck
Bagikan palet warna (`#070B14`, `#0D1320`, `#10B981`, `#EF4444`, `#F59E0B`, `#38BDF8`) dan font (`Plus Jakarta Sans` + `JetBrains Mono`) yang **sama persis** ke pembuat **Poster 4:5 (`1080×1350`)** dan **Pitch Deck**, sehingga screenshot aplikasi yang masuk ke poster menyatu mulus seperti produk startup matang.

---

## 3. 5 Upgrade Layout Prioritas Tinggi (Urut dari Dampak Terbesar)

### Prioritas 1 — Beri Napas ke Peta (Map-First Viewport di Laptop 1366×768)
- **Masalah saat ini:** `TopHeader` (~56px) + `ScenarioBar` (~60px) + `HitlDecisionDrawer` (`max-h-[46vh]`) membuat peta di laptop standar hanya tersisa celah sempit `~260px` saat kartu HITL terbuka.
- **Target desain (`TopHeader.tsx`, `ScenarioBar.tsx`, `page.tsx`, `HitlDecisionDrawer.tsx`):**
  - Rampingkan `TopHeader` ke `h-12` (`48px`) satu baris padat.
  - Jadikan `ScenarioBar` strip horizontal ringkas `h-11` (`44px`): cukup ikon + judul singkat per skenario, pindahkan penjelasan panjang ke `title`/tooltip hover (hemat ~30px tinggi layar).
  - Di `HitlDecisionDrawer.tsx` (mode desktop `compact === false`), tambahkan tombol **Ringkas / Perluas** (collapse toggle) dan batasi tinggi default ke `max-h-[38vh]` agar **peta selalu menguasai ≥ 58–62% tinggi kolom tengah** meski Plan A/B terbuka.

### Prioritas 2 — Floating Corridor HUD di Pojok Kiri-Atas Peta (`CorridorMap.tsx`)
- **Masalah saat ini:** Saat halaman pertama kali dibuka (*idle*), pengunjung belum melihat ringkasan status koridor secara instan di atas peta.
- **Target desain:** Tambahkan 1 strip kaca tipis (`bg-[#070B14]/80 backdrop-blur-md border border-slate-700/50 rounded-lg px-3 py-1.5`) di pojok kiri-atas peta berisi 3 metrik hidup:
  - `6 Armada` · `7 Titik Aman` · Status dinamis (`Koridor Normal` saat idle, berubah ke badge merah/amber `1 Gangguan Aktif` saat ada run berjalan / menunggu HITL).
  - Pastikan tidak menutupi tombol zoom MapLibre (taruh kontrol zoom di kanan-atas/kanan-bawah, HUD di kiri-atas).

### Prioritas 3 — Pertegas Hero KPI & Hirarki Kartu HITL (`HitlDecisionDrawer.tsx`)
- **Masalah saat ini:** Kartu Plan A & Plan B terasa padat dan angka penyelamatan Rupiah kurang menonjol dibanding label lainnya.
- **Target desain:**
  - Struktur 2 kolom sejajar (`grid-cols-1 xl:grid-cols-2 gap-3`) tanpa nested box berlebihan.
  - Di tiap kartu:
    1. **Baris atas:** Badge `PLAN A` / `PLAN B` + nama strategi + pill tipis `Rekomendasi AI` (khusus opsi rekomendasi).
    2. **Titik fokus tengah:** Label kecil `Net Rupiah Diselamatkan` + **Hero angka `text-2xl font-mono font-bold text-emerald-400 tabular-nums`**.
    3. **Baris metrik ringkas (3 item sejajar):** `Spoilage` · `SLA Telat` · `Titik Handoff Aman` (plus badge `Bypass Banjir` / `Estimasi Fallback` bila relevan).
  - **Bar aksi bawah:** 1 input catatan dispatcher ringkas + 1 tombol CTA utama solid emerald **`Setujui & Dispatch`** + 1 tombol sekunder netral **`Tolak & Eskalasi`**.
  - **Catatan aksesibilitas:** Hindari `<button>` bersarang di dalam elemen `role="button"` pada kartu opsi (pakai `<div role="radiogroup">` + struktur radio/button yang bersih).

### Prioritas 4 — Rampingkan `FleetSidebar.tsx` & Pertajam `AgentTracePanel.tsx`
- **`FleetSidebar.tsx`:**
  - Ubah kartu-kartu armada yang berat menjadi list vertikal rapat (`divide-y divide-slate-800/70`) dengan **aksen garis kiri 3px** sesuai status (merah = `DISRUPTED`, hijau = armada penyelamat yang disorot, netral = `IN_TRANSIT`/`IDLE`).
  - Tampilkan kode truk (`TRK-04`), badge zona termal (`DUAL_ZONE`/`FROZEN`/`CHILLED`), suhu mono (`-13.5°C`), dan bar kapasitas tipis (`h-1.5`) dalam 2 baris bersih; daftar muatan tampil saat diklik expand.
- **`AgentTracePanel.tsx`:**
  - Buat langkah `ADAPTIVE_BRANCH` paling menonjol (garis kiri amber + latar tipis `bg-amber-500/8`) supaya juri langsung melihat momen agen bercabang secara non-linear.
  - Buat langkah `TOOL_CALL` / `TOOL_RESULT` lebih ringkas (1–2 baris ringkasan + latensi `ms` rata kanan + tombol kecil `JSON`).
  - Jika `activeRun` belum ada, buat empty state lebih operasional (tampilkan alur 4 langkah singkat: *Deteksi → Cuaca & Rute OSRM → Optimasi Termal → Persetujuan HITL*).

### Prioritas 5 — Polish Pengalaman Mobile `< 768px` (`MobileBottomSheet.tsx` & `ScenarioBar.tsx`)
- Pertahankan peta di `42vh` atas + tombol CTA penuh **`Simulasi Penyelamatan 1-Klik`** yang langsung terlihat tanpa scroll.
- Pastikan ketika agen selesai ke `PAUSED_AWAITING_HITL`, tab **`Keputusan HITL`** punya indikator dot aktif yang jelas dan kartu `PLAN_A` + tombol `Setujui & Dispatch` nyaman ditekan dengan satu ibu jari (min tap target `44px`, nol overflow horizontal).

---

## 4. Fitur & Interaksi Wajib yang TIDAK BOLEH Hilang Saat Redesign

Sebelum menganggap redesign selesai, pastikan seluruh elemen interaktif berikut masih ada dan terhubung ke handler-nya:

- [ ] **Hover / klik Plan A vs Plan B** langsung menukar garis rute & highlight armada di `CorridorMap` (`onHoverOption` & `onSelectOption`).
- [ ] **Badge transparansi cuaca & hazard** di `TopHeader`: menampilkan suhu Open-Meteo, `Fallback` jika cuaca fallback, dan badge amber **`Overlay Hazard 0.58x`** saat `hazard_overlay_active === true` (Scenario 2).
- [ ] **Badge transparansi fallback & provider LLM** di `AgentTracePanel`: menampilkan `providerLabel` aktif dan badge `Fallback Mode` jika OSRM/Open-Meteo fallback.
- [ ] **Tombol post-approval** di `HitlDecisionDrawer` saat `APPROVED_DISPATCHED`:
  - `Download Manifest PDF` (link ke `getManifestPdfUrl`)
  - `Lihat Dispatch Webhook JSON` (toggle JSON + tombol salin, tampil saat `dispatch_webhook_json` ada)
  - `Rantai Audit SHA-256 Terverifikasi` (memicu `onOpenAuditModal`)
- [ ] **Modal `Lapor Insiden Bebas`** tetap mendukung klik koordinat langsung di peta (`isPickingMapPoint`, `onTogglePickMapPoint`, `customCoords`).
- [ ] **Modal `Audit SHA-256`** & **konfirmasi `Reset Demo`** di `TopHeader` tetap bisa ditutup dengan tombol `Escape` dan klik backdrop.
- [ ] **Disabled state** selama loading awal (`isLoadingInitial`), analisis (`isAnalyzing`), resolve (`isResolving`), dan reset (`isResetting`) tetap aktif supaya tidak terjadi klik ganda liar.

---

## 5. Cara Setup Lokal & Workflow Git untuk Tim Frontend

### A. Clone & Buat Branch Khusus UI
Jangan langsung push ke `main`. Buat branch sendiri:

```bash
git clone https://github.com/R1Blmmakan/Alira.git
cd Alira
git checkout -b feat/ui-polish
```

### B. Jalankan Backend + Frontend Lokal

**Terminal 1 — Backend (`http://localhost:8000`):**
```powershell
Set-Location apps\api
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
Copy-Item .env.example .env
# Isi minimal 1 API key gratis (OpenRouter / Groq / Gemini) di apps\api\.env
# JANGAN PERNAH commit file .env!
.\.venv\Scripts\uvicorn.exe app.main:app --reload --port 8000
```

**Terminal 2 — Frontend (`http://localhost:3000`):**
```powershell
Set-Location apps\web
npm install
npm run dev
```

Buka `http://localhost:3000`. Next.js otomatis hot-reload setiap kamu menyimpan file di `apps/web/src/`.

---

## 6. Gate Verifikasi Wajib Sebelum Push / Pull Request

Setiap selesai melakukan perubahan, **wajib jalankan 2 perintah ini dari root repo** dan pastikan keduanya exit `0` tanpa error:

```powershell
npm --prefix apps/web run typecheck
npm --prefix apps/web run build
```

**Checklist Uji Klik Manual (3 Menit):**
1. **Desktop `1366×768` & `1440×900`:** Jalankan Scenario 1 (`Truk #04 Mogok + Suhu Kritis`) → pastikan peta tidak kejepit saat `HitlDecisionDrawer` terbuka → hover Plan A/B (rute peta berubah mulus, marker tidak kedip) → klik `Setujui & Dispatch` → cek PDF terbuka & modal SHA-256 valid.
2. **Scenario 2 (`Banjir Koridor Bekasi`):** Pastikan poligon banjir kuning muncul di peta, badge `Overlay Hazard` tampil di `TopHeader`, dan langkah `ADAPTIVE_BRANCH` mencolok di `AgentTracePanel`.
3. **Scenario 3 (`Order Vaksin Darurat Depok`):** Pastikan Plan A (`In-Route Absorption`) & Plan B (`Dedicated Hub Reserve`) tampil rapi berdampingan.
4. **Custom Mode:** Klik `Lapor Insiden Bebas` → klik titik di peta → kirim laporan teks bebas.
5. **Mobile DevTools (`390×844`):** Pastikan tidak ada horizontal scroll, tombol `Simulasi Penyelamatan 1-Klik` langsung terlihat di viewport pertama, dan 3 tab `MobileBottomSheet` berpindah mulus.
6. **Cek `git status`:** Pastikan **hanya** file di Zona Hijau / Kuning (`apps/web/src/...`) yang berubah dan tidak ada `.env` yang ikut ter-stage!
