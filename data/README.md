# Data

This folder holds only the small processed demo slices that the app replays. Raw data is never
committed: it stays outside the repository (by default in `../Dataset/_extracted`), and
`.gitignore` excludes `data/raw/`, `Dataset/` and `*.FPA`. The processed slices must stay below
20 MB in total; the build script enforces this.

## Sources and credits

Both datasets are published on the DOE Geothermal Data Repository (GDR) under a Creative Commons
Attribution (CC-BY) license. Please credit them when you reuse the slices.

| Dataset | What SHUT-IN uses | Citation |
|---|---|---|
| **GDR 1379**, Utah FORGE: Well 16A(78)-32 Stimulation Data (April, 2022) | Liberty Oilfield Services `.FPA` pumping telemetry, Stages 1–3 (1 s: treating pressure, line pressure, slurry rate, temperature) | McLennan, J. (2022). Energy and Geoscience Institute at the University of Utah. <https://gdr.openei.org/submissions/1379>, doi:[10.15121/1871203](https://doi.org/10.15121/1871203) |
| **GDR 1558**, Utah FORGE: Microseismic Event Catalogues from the Well 16A(78)-32 Stimulation in April, 2022 | Final GES microseismic catalogue, one `.xlsx` per stage (`FORGE16AApril22AllStage {1,2,3}.xlsx`) | Dyer, B., Karvounis, D. & Bethmann, F., Geo-Energie Suisse (2023). University of Utah Seismograph Stations. <https://gdr.openei.org/submissions/1558> |

Not used:

- the plug pressure-test recordings in GDR 1379 (`Stage 2 Plug PressureTest.FPA`,
  `Stage 3 Plug Pressure Test.FPA`), which are not stimulation stages;
- the preliminary catalogue (`seismic_prelim_2022/`, doi:10.15121/1879450), which GDR 1558
  supersedes.

No GDR 1283 directional survey is included. The well trajectory in the slices is the
`check_shot_fallback`: the located check shots of all three stages (one per stage), pooled and
ordered by depth. It is a short segment near the stimulated interval, not the full well path.

## Contents of `processed/`

One directory per stage, `processed/stage{1,2,3}/`, written by
`core/scripts/build_demo_slices.py` through `shutin_core.ingest.slices`:

| File | Contents |
|---|---|
| `telemetry.parquet` | Every 1 s frame of the stage `.FPA`: `t_utc`, `p_treat_psi`, `p_line_psi`, `q_slurry_bpm`, `temp_f`, `v_inj_bbl` (cumulative trapezoidal integral of slurry rate), `post_telemetry` |
| `events.parquet` | Every catalogue row, check shots and unlocated events included: `origin_utc`, `x_ft` (East), `y_ft` (North), `depth_tvd_ft` (TVD, positive down; origin at ground level at the 16A wellhead), `mw` (null for the −20 sentinel), `cluster_id`, `quality` (`verified` = `L2 msmx`, `low_confidence` = `Boot msmx`, `unlocated` = `Unloc msmx`, `check_shot` = `L2 Check`), `error_ft`, `location_method` |
| `trajectory.parquet` | Well trajectory points (`x_ft`, `y_ft`, `depth_tvd_ft`, `md_ft`) |
| `manifest.json` | Provenance: `.FPA` ingest metadata (source label, applied clock offset, source-clock start, row count), `n_ingested`, the clock-alignment result for the configured offset, the trajectory source and the dataset credits |

Conventions:

- All timestamps are timezone-aware UTC. The catalogue is already in UTC. The `.FPA` clock is
  converted with `clock.pumping_clock_offset_h` from `config/app.yaml` (−5, i.e. UTC−5, so
  `t_utc = t_local + 5 h`). The hour-level offset is checked against the catalogue (below); the
  minute-level offset is not verified.
- Field units: psi, bpm, bbl, ft, °F. Missing values are Parquet nulls, never sentinels.
- Nothing is filtered: exclusions (check shots out of statistics, unlocated events out of 3D views)
  are applied by the core at read time.

## Rebuilding the slices

From the repository root, with the core package installed with its ingest extra
(`pip install -e "core[dev,ingest]"`):

```
python core/scripts/build_demo_slices.py --raw-dir ../Dataset/_extracted
```

`--raw-dir` can be replaced by the `SHUTIN_RAW_DIR` environment variable; without either, the
script looks in `../Dataset/_extracted`. Inside the raw directory the stage files are found by name
(`... Stage N.FPA`, and `FORGE16AApril22AllStage N.xlsx` inside the
`Dyer_Karvounis_Bethmann_April_2022_UtahFORGE` folder). Use `--fpa N=PATH`, `--catalogue N=PATH`
or `--survey PATH` to point at other files, and `--help` for every option.

Before writing, the script checks the clock alignment for each stage. It finds downhole pump
start (slurry rate > 1 bpm and treating pressure > 500 psi), counts located events in the 30 min
before and after it for the candidate offsets −7, −6, −5, −4, +5 and +6 h, and prints the table.
The build fails with exit code 3, writing nothing, if the configured offset does not give
`n_post > 0` and `n_pre / max(1, n_post) <= 0.1`. It fails with exit code 4 if the slices reach
20 MB. The settings come from the `alignment` block of `config/app.yaml`.
