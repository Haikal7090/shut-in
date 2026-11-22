# Panduan Setup Kiro untuk SHUT-IN

Folder `shut-in/` ini adalah **calon root repo**. Isinya baru draf `.kiro/steering/`,
`.kiro/specs/shut-in-core/requirements.md`, dan dokumen di `docs/`. Belum ada kode sama sekali.
Semua kode ditulis lewat Kiro supaya jejak spec-driven development-nya terlihat di repo.

## 1. Repo (lead teknis)
1. Di GitHub, buat repo **public** `shut-in` (cek dulu apakah namanya bentrok) dengan lisensi **MIT**.
   Pastikan lisensinya muncul di bagian About.
2. Clone repo itu, lalu salin isi folder ini (`.kiro/`, `docs/`) ke dalamnya.
3. Cek `.gitignore`: tidak boleh ada `.kiro`. Tambahkan `data/raw/` dan `*.FPA` supaya data mentah tidak ikut ter-commit.
4. Commit pertama: `chore: seed steering and requirements for SHUT-IN`.

## 2. Spec di Kiro (urutan penting)
1. Buka repo di Kiro IDE. Cek panel **Steering**: keempat file harus terbaca
   (`product`, `tech`, `domain-physics`, `design-system`).
2. Buka spec `shut-in-core`. Minta Kiro **mereview requirements** (misalnya: "Review this requirements doc
   against the steering files; flag gaps or ambiguities"). Perbaiki yang perlu, lalu commit.
3. Minta Kiro **generate `design.md`**. Pastikan isinya mencakup:
   - kontrak data Pydantic: `TelemetryFrame`, `SeismicEvent`, `StressState`, `FaultPlane`,
     `SlipAssessment`, `ReplayState`, `MediumMessage` (dan `ForecastResult` untuk P2);
   - endpoint API dan daftar tool MCP;
   - alur replay dan alur alert The Medium (sinkron vs asinkron).
   **Kunci kontrak data ini di hari pertama.** Setelah itu ketiga anggota bisa kerja paralel.
4. Minta Kiro **generate `tasks.md`**. Kelompokkan task per pemilik (lead / seismik / geomekanika).
   Jalankan task dengan tombol **Start task** supaya lebih hemat kredit.

## 3. Hooks yang disarankan
Buat hook lewat panel **Agent Hooks** di Kiro, supaya formatnya pasti benar. Usulan:

| Hook | Pemicu | Aksi agen |
|---|---|---|
| **Physics test guard** | file disimpan di `core/shutin_core/**` | jalankan pytest + Hypothesis untuk modul itu; kalau gagal, jelaskan penyebabnya |
| **Schema sync** | `core/shutin_core/schemas.py` disimpan | regenerate tipe TypeScript di `web/src/types/` |
| **Units & no-LLM-math lint** | file disimpan di `agent/**` atau `mcp_server/**` | cek bahwa tidak ada angka fisika yang di-hardcode atau dihitung di prompt; setiap angka harus dari tool |
| **Steering drift check** | manual / sebelum commit besar | bandingkan kode baru dengan `domain-physics.md` (satuan, zona waktu, tier kualitas) |
| **Provenance update** | file disimpan di `config/stress_state.yaml` | tolak nilai tanpa `source`; perbarui teks panel provenance |

Batasi pemicu hook ke folder tertentu supaya kredit tidak habis setiap kali auto-save.

## 4. MCP: satu server, dua pemakai
- Daftarkan `mcp_server/` di konfigurasi MCP Kiro. Dengan begitu agen Kiro bisa query data FORGE asli
  saat coding, misalnya: "berapa event L2 di Stage 3 di atas Mw 0,5?".
- Server yang sama dipanggil oleh The Medium di aplikasi. Ceritakan hal ini di write-up.

## 5. Catat untuk write-up (sejak hari pertama)
Siapkan `docs/KIRO-LOG.md` dan isi sedikit setiap hari: prompt penting, hook yang menangkap bug,
property test yang gagal lalu diperbaiki, dan perbandingan spec-driven vs vibe coding.
Juri secara eksplisit menanyakan semua ini: specs, hooks, steering, MCP, **PBT**, powers,
custom agents, dan IDE vs CLI.

## 6. Hal yang masih TODO (jangan dikarang)
- [x] Nilai σv, σh,min, σH,max, Pp, azimut, dan μ sudah ada di `config/stress_state.yaml`
      (sumber utama: Brisson & Lecampion 2026, dibaca verbatim).
- [ ] Cek ulang angka sumber sekunder bertanda `snippet` (Ye & Ghassemi 2024; studi core GDR 1438)
      langsung dari PDF-nya. Xing et al. 2020 belum terbaca (HTTP 403), jadi unduh manual lewat browser.
- [ ] Anggota geomekanika: selidiki kenapa ISIP sekitar 1.300 psi di atas Shmin literatur.
      Hasilnya bisa jadi bahan write-up yang menarik.
- [ ] File survey 16A (GDR 1283, `16A(78)-32 Survey.xlsx`) untuk lintasan sumur di 3D.
- [ ] Verifikasi offset jam data pemompaan sampai level menit (Requirement 3).
- [ ] Pilih provider LLM untuk The Medium. Fallback berbasis aturan tetap wajib.
