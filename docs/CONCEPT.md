# SHUT-IN — Konsep Proyek (Kiroween 2026)

> **"The pumps stopped. The ground didn't."**
> Kategori: **Frankenstein** · Bonus incaran: Best Student Project (Frankenstein), Best Demo, Bonus Blog Prize
> Deadline: **5 Des 2026, 05.00 WIB** · Klaim kredit Kiro: **sebelum 1 Des 2026** (ketiga anggota)

---

## 1. Pitch satu paragraf
SHUT-IN adalah ruang kendali stimulasi hidraulik yang **mendengarkan bumi**. Aplikasi ini memutar ulang (replay) data asli stimulasi sumur geotermal **Utah FORGE 16A(78)-32 (April 2022)**: tekanan dan laju pompa per detik, ditambah **36.641 event mikroseismik** dalam 3D. Mesin fisika yang deterministik menghitung statistik seismik, slip tendency pada patahan yang "menyala", dan forecast risiko gempa. Copilot AI bernama **The Medium** menerjemahkan semua itu ke bahasa operator: memberi peringatan, menjalankan skenario *what-if*, dan menyusun laporan. Setiap angka yang ia ucapkan berasal dari tool, bukan tebakan.

## 2. Masalah dan pengguna
- **Masalah nyata.** Stimulasi hidraulik (geotermal EGS maupun migas) bisa memicu gempa. Proyek EGS **Basel (2006)** dan **Pohang (2017)** dihentikan karena hal ini. Gempa terbesar sering terjadi **setelah pompa dimatikan** (*trailing seismicity*), saat operator merasa sudah aman.
- **Pengguna:** completion/stimulation engineer dan tim monitoring seismik (operasi dan latihan), serta regulator dan pemangku kepentingan (laporan pasca-job).
- **Bukti dari data kita sendiri:** di Stage 3, event terbesar (**Mw 1,26**) terjadi sekitar **2 jam setelah shut-in**.

## 3. Produk: satu mesin, tiga mode
| Mode | Pertanyaan yang dijawab | Prioritas |
|---|---|---|
| **LIVE** | "Apa yang sedang terjadi di bawah sana?" Replay tekanan/laju, awan 3D, traffic light, peringatan The Medium | **P1 (wajib)** |
| **Geomekanika** (lapisan di semua mode) | "Seberapa dekat patahan ini dengan slip?" Bidang patahan di-fit dari awan event (PCA, divalidasi terhadap bidang publikasi N15°E/80°). Tegangan diambil dari literatur FORGE, dengan skenario σh,min alternatif dari ISIP. Hasilnya slip tendency (berupa rentang) dan ΔCFS terhadap tekanan saat itu | **P1 (wajib)** |
| **FORECAST** | "Kalau saya lanjut X bbl di laju Y, apa risikonya?" Seismogenic index + Gutenberg-Richter, Omori setelah shut-in | P2 |
| **DEBRIEF** | "Apa yang terjadi dan apa pelajarannya?" Timeline kejadian penting dan laporan otomatis | P3 |

Aturan scope: kalau P1 sudah selesai dan dipoles, proyek **layak submit**. P2 dan P3 hanya dikerjakan kalau P1 sudah stabil.

## 4. Arsitektur
```
 Dataset GDR (FPA 1 s, katalog GES, Pason)
          │  ingest + penyelarasan waktu (UTC)
          ▼
 ┌──────────── shutin_core (Python, deterministik, dites) ────────────┐
 │ replay │ seismic_stats (b, Mc, Σ, Omori) │ geomech (PCA, Ts, ΔCFS) │
 └────────────────────────────────────────────────────────────────────┘
          │                         │
     FastAPI (REST)           MCP server (tools)
          │                         │            ╲
     Frontend React +        The Medium (agen)    Kiro IDE (agen Kiro juga
     Plotly 3D + Tailwind    di dalam aplikasi     memakai MCP yang sama
                                                   saat development)
```
**Poin Frankenstein:** telemetri pompa frac (migas) + seismologi (geotermal) + geomekanika + LLM + visual 3D web, dijahit jadi satu organisme.
**Poin Kiro:** server MCP yang sama dipakai The Medium di aplikasi **dan** oleh agen Kiro saat kita coding (Kiro bisa query data FORGE langsung).

## 5. Data (sudah terverifikasi)
| Sumber | Isi | Catatan |
|---|---|---|
| GDR 1379, Stage 1–3 `.FPA` | Treating pressure, line pressure, slurry rate, densitas; **1 detik** | Jam kemungkinan **UTC−5** (cek level jam; offset menit harus diverifikasi) |
| GDR 1558, katalog final GES | 36.641 event (7.428 dicek manual), XYZ ft, Mw, kualitas, cluster; **UTC** | `Boot msmx` = lokasi kurang andal; `Unloc` = tanpa lokasi |
| Ringkasan job (email/synopsis) | ISIP, FG, breakdown, step-down | Untuk kalibrasi geomekanika |
| Pason EDR (opsional) | Tekanan wellhead kontinu, flowback | Untuk fase setelah shut-in |
| GDR 1283 survey 16A (perlu diunduh) | Lintasan sumur | Untuk menggambar sumur di 3D |

Angka kunci: Stage 1 maks 6.135 psi / 54,8 bpm; Stage 2 breakdown 6.817 psi @ 4,7 bpm, maks 7.077 psi; Stage 3 maks 7.229 psi; Mw maks 1,29 (S2) dan 1,26 (S3).

## 6. Momen demo (video ≤ 3 menit)
1. **0:00–0:20 Hook.** Suara pompa, lalu shut-in dan layar hening. Teks: *"The pumps stopped. The ground didn't."*
2. **0:20–0:50 Masalah.** Basel/Pohang, siapa penggunanya, dan kenapa LLM biasa tidak boleh "menebak" fisika.
3. **0:50–2:10 Demo LIVE Stage 3.** Breakdown → awan tumbuh → patahan menyala dan slip tendency naik → lampu kuning → The Medium merekomendasikan penurunan laju (dengan angka dan sumbernya) → shut-in → **Mw 1,26 muncul 2 jam kemudian** → lampu merah.
4. **2:10–2:40 Kiro.** Folder `.kiro/` (steering, specs, hooks, PBT), MCP yang dipakai bersama.
5. **2:40–3:00 Penutup.** Dampak, link app, repo.

## 7. Pemetaan ke kriteria juri
| Kriteria | Jawaban kita |
|---|---|
| Potential Impact | Masalah keselamatan nyata (gempa terinduksi), pengguna jelas, data asli |
| Technological Implementation | Spec-driven, steering, hooks, **PBT**, MCP dipakai bersama, custom agent (opsional) |
| Design | Produk utuh tiga mode, design system dikunci di steering, tema seram yang **membantu fungsi** |
| Innovation/Idea | Fault plane dari awan seismik → geomekanika → forecast → copilot, dari dataset publik DOE |
| Presentation | Momen trailing seismicity yang dramatis dan **asli dari data** |

## 8. Tim
| Orang | Tanggung jawab |
|---|---|
| **Lead teknis** | Setup Kiro (steering/hooks/specs), frontend + 3D, MCP + agen The Medium, integrasi, deploy |
| **Seismik** | Ingest data dan penyelarasan waktu, b-value/Mc, seismogenic index, Omori, forecast |
| **Geomekanika + cerita** | State tegangan (ISIP + literatur FORGE), fit bidang PCA, slip tendency/ΔCFS, naskah video, write-up, blog |

**Aturan kerja paralel:** hari pertama, kunci kontrak data (skema JSON) di `design.md`. Frontend boleh memakai data dummy berformat sama.

## 9. Timeline
| Tanggal | Target |
|---|---|
| 23 Nov | Semua join Devpost + klaim kredit; repo GitHub publik + lisensi MIT; steering + requirements masuk Kiro, lalu generate `design.md` + `tasks.md` |
| 24–26 Nov | Ingest + penyelarasan waktu; skeleton FastAPI + MCP; UI shell dengan data dummy |
| 27–29 Nov | Statistik seismik + geomekanika (dengan PBT); replay LIVE tersambung end-to-end |
| 30 Nov–1 Des | The Medium (agen + tool + fallback); traffic light; poles UI. **Batas klaim kredit** |
| 2 Des | **P1 beku.** Deploy publik. P2 (Forecast) hanya kalau sempat |
| 3 Des | Rekam + edit video, write-up Kiro, README, blog |
| 4 Des | Cadangan, cek checklist submission, **submit sebelum 5 Des 05.00 WIB** |

## 10. Risiko dan mitigasi
| Risiko | Mitigasi |
|---|---|
| Offset waktu salah, event muncul di waktu yang salah | Offset bisa dikonfigurasi; validasi lewat onset event vs saat pompa menyala; ada test khusus |
| Nilai tegangan FORGE belum pasti | File konfigurasi dengan kolom `source` untuk tiap nilai; UI menampilkan asumsi |
| Latensi atau biaya LLM | Agen berjalan asinkron; fallback berbasis aturan supaya demo tetap jalan tanpa LLM |
| Design terlihat seperti prototipe | Design system di steering; Plotly + komponen siap pakai; tanpa Streamlit |
| Scope creep | P1 dulu; beku tanggal 2 Des |

## 11. Checklist aturan resmi (dari halaman Devpost)
- [ ] Repo **GitHub** publik (bukan GitLab/Bitbucket), lisensi open-source **terlihat di About**
- [ ] Folder `/.kiro` di root, **tidak** di-`.gitignore`
- [ ] URL aplikasi yang bisa dicoba juri
- [ ] Video < 3 menit, **YouTube publik**, tanpa musik berhak cipta
- [ ] Write-up penggunaan Kiro (specs, hooks, steering, MCP, PBT, powers, custom agents, IDE vs CLI)
- [ ] Data Best Student: LinkedIn, email mahasiswa, tahun dan jurusan, nama kampus untuk tiap anggota
- [ ] Atribusi dataset (CC-BY): GDR 1379, GDR 1558 (Dyer, Karvounis & Bethmann / Geo-Energie Suisse)
