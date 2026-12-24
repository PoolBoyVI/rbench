# Comparison of 7 runs

## Result

Lead: alder leads Birch by 10.5 % in the mean of zones; Birch's median frame time is 11.4 % longer: beyond the 3 % noise rule; caveat: warm state differs (alder: warm lap; Birch: none); frames shown differs (alder: through Streamline; Birch: without Streamline); hook build differs (alder: hook pack 1; Birch: hook d1d1d1d1); plugin build differs (alder: hook pack 1; Birch: plugin e1e1e1e1); runner rights differs (alder: standard (medium integrity); Birch: inherit (high integrity)); tool version differs (alder: 0.1.0; Birch: 0.4.0); route not recorded in 1 run; save not recorded in 1 run; weather not recorded in 1 run.

- Warning: alder: one valid run: its spread is not known.
- Zone 1 island-road: alder, +9.9 % over Birch.
- Zone 2 downtown: alder, +11.1 % over Birch.
- spruce v3.0.0 (release, exe 0c0c0c0c): not ranked: hook differs.
- Left out, run 20261105T094000Z-birch-a: invalid: the run failed: the script hook did not come up in time (the hook was not ready 120 s after the start; its log: empty or missing).
- Left out, run 20261105T100000Z-spruce-a: invalid: the run failed: the script hook stayed inert in the runner (VISE loaded no plugin).
- Left out, run 20261105T091000Z-alder-a: its conditions differ from the other repeats of its build: save.

The unit is the runner build: the repeats of a build are summed up by their median and never ranked against each other. The metric is the mean of the zones' frame rates (each zone the same weight).

A lead is called only when the leader's mean of zones is at least 3 % above the runner-up's and the runner-up's median frame time is at least 3 % longer than the leader's; when the repeats of a build spread more than that, their spread is the noise to clear instead. Identical runs differ by a few percent in a zone's mean frame rate, and a single long freeze moves the mean but not the median. Lows, high percentiles, stutter counts and the pooled frame rate are shown as information and never decide who is fastest.

## Ranking

| # | Runner build | Mean of zones (fps) | Runs used | Spread | vs leader | Median frame time (ms) | 1 % low (fps) | Pooled fps (information) |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | alder v1.0.0 (release, exe 0a0a0a0a) | 40.00 | 1 of 2 | not known (one run) | leader | 24.60 | 24.00 | 39.60 |
| 2 | Birch v2.0.0 (release, exe 0b0b0b0b) | 36.20 | 2 of 3 | 1.10 % | -9.5 % | 27.40 | 21.72 | 35.84 |
| - | spruce v3.0.0 (release, exe 0c0c0c0c) | 33.00 | 1 of 2 | not known (one run) | not ranked | 30.00 | 19.80 | 32.67 |

## Zones

Mean FPS of each zone, the median of the build's repeats; higher is better.

| Zone | alder v1.0.0 (release, exe 0a0a0a0a) | Birch v2.0.0 (release, exe 0b0b0b0b) | spruce v3.0.0 (release, exe 0c0c0c0c) | Lead |
| --- | --- | --- | --- | --- |
| 1 island-road | 42.00 | 38.20 | 35.00 | alder, +9.9 % over Birch |
| 2 downtown | 38.00 | 34.20 | 31.00 | alder, +11.1 % over Birch |

## Can these builds be compared?

- The same in every run (blocking): route: virage-reference (fingerprint a1b2c3d4e5f6); zones: 1, 2; preset: a (sha256 pra); title temporal AA: 1; save: 5a7e00000001; profile container: v8 (sha256 c0c0c0c0c0c0); graphics card: Example GPU; graphics driver: 100.00; display: 3840x2160@60; power: on mains, power plan Balanced; lid: open; drawn over the picture: nothing; frame source: PresentMon 2.6.1, v1 metrics, start of the Present call, swap chain with the most presents; weather: as the route sets it; frame generation: as the preset sets it; game settings in force: the pins and the Series X values.
- Different (blocking: builds that differ are not ranked together): hook: shvi; vise.
- Different (caveat: named beside the lead, never a block): warm state: warm lap; none; frames shown: through Streamline; without Streamline; hook build: hook pack 1; hook d1d1d1d1; plugin build: hook pack 1; plugin e1e1e1e1; runner rights: standard (medium integrity); inherit (high integrity); tool version: 0.1.0; 0.4.0.
- Not recorded in some runs (caveat): route: 20261105T093000Z-birch-a; save: 20261105T093000Z-birch-a; weather: 20261105T093000Z-birch-a; 20261105T095000Z-spruce-a.
- Information: runner build: v1.0.0 (release, exe 0a0a0a0a); v2.0.0 (release, exe 0b0b0b0b); v3.0.0 (release, exe 0c0c0c0c); save kind: own; graphics vendor verified: nvidia; nvidia (verified).

## Runs

| Run | Column | Runner build | Repeat | Verdict | Used | Mean of zones | Pooled fps | Median frame time (ms) | 1 % low |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 20261105T090000Z-alder-a | alder #1 | alder v1.0.0 (release, exe 0a0a0a0a) | 1 | VALID | yes | 40.00 | 39.60 | 24.60 | 24.00 |
| 20261105T091000Z-alder-a | alder #2 | alder v1.0.0 (release, exe 0a0a0a0a) | 2 | VALID | no | 40.40 | 40.00 | 24.70 | 24.24 |
| 20261105T092000Z-birch-a | birch #1 | Birch v2.0.0 (release, exe 0b0b0b0b) | 1 | VALID, WITH WARNINGS | yes | 36.00 | 35.64 | 27.20 | 21.60 |
| 20261105T093000Z-birch-a | birch #2 | Birch v2.0.0 (release, exe 0b0b0b0b) | 2 | VALID, WITH WARNINGS | yes | 36.40 | 36.04 | 27.60 | 21.84 |
| 20261105T094000Z-birch-a | birch #3 | Birch v2.0.0 (release, exe 0b0b0b0b) | 3 | INVALID | no | - | - | - | - |
| 20261105T095000Z-spruce-a | spruce #1 | spruce v3.0.0 (release, exe 0c0c0c0c) | 1 | VALID | yes | 33.00 | 32.67 | 30.00 | 19.80 |
| 20261105T100000Z-spruce-a | spruce #2 | spruce v3.0.0 (release, exe 0c0c0c0c) | 2 | INVALID | no | - | - | - | - |

## The game's own settings

The settings the presets pin in the game itself, the game's start values, the game's settings file the run could load, and the settings profile container. 'unproven' means the run's files do not show the value.

|  | alder #1 | alder #2 | birch #1 | birch #2 | birch #3 | spruce #1 | spruce #2 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Title's start values | not shown | not shown | not shown | not shown | not shown | not shown | not shown |
| settings.xml the title could load | none | none | none | none | none | none | none |
| Settings profile container | v8 (sha256 c0c0c0c0c0c0) | v8 (sha256 c0c0c0c0c0c0) | v8 (sha256 c0c0c0c0c0c0) | v8 (sha256 c0c0c0c0c0c0) | none in the data folder | v8 (sha256 c0c0c0c0c0c0) | v8 (sha256 c0c0c0c0c0c0) |
| check title.settings | - | - | - | - | - | - | - |
| check title.console_preset | - | - | - | - | - | - | - |
| check title.settings_file | pass | pass | pass | pass | pass | pass | pass |
| check title.profile_container | - | - | - | - | - | - | - |

## How the frames reached the screen

|  | alder #1 | alder #2 | birch #1 | birch #2 | birch #3 | spruce #1 | spruce #2 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Present mode | Hardware: Independent Flip | Hardware: Independent Flip | Hardware: Independent Flip | Hardware: Independent Flip | - | Hardware: Independent Flip | - |

## Validity of each run

- **alder #1** (20261105T090000Z-alder-a): VALID
- **alder #2** (20261105T091000Z-alder-a): VALID
- **birch #1** (20261105T092000Z-birch-a): VALID, WITH WARNINGS
  - Warning: 1 check(s) gave a warning: conditions.streamline
- **birch #2** (20261105T093000Z-birch-a): VALID, WITH WARNINGS
  - Warning: 1 check(s) gave a warning: conditions.streamline
- **birch #3** (20261105T094000Z-birch-a): INVALID
  - the run failed: the script hook did not come up in time (the hook was not ready 120 s after the start; its log: empty or missing)
  - no measured pass has figures
  - the frame capture is not healthy: PresentMon wrote no capture file
- **spruce #1** (20261105T095000Z-spruce-a): VALID
- **spruce #2** (20261105T100000Z-spruce-a): INVALID
  - the run failed: the script hook stayed inert in the runner (VISE loaded no plugin)
  - no measured pass has figures
  - the frame capture is not healthy: PresentMon wrote no capture file
