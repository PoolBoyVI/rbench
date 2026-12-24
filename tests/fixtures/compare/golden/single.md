# Comparison of 5 runs

## Result

Lead: alder leads Birch by 24.4 % in the mean of zones; Birch's median frame time is 25.3 % longer: beyond the 3 % noise rule.

- Warning: one valid run each: the repeat spread is not known.
- Zone 1 island-road: alder, +29.0 % over Birch.
- Zone 2 downtown: alder, +19.4 % over Birch.
- spruce v3.0.0 (release, exe 0c0c0c0c): not ranked: none of its runs is usable (see excluded).
- Left out, run 20261104T091000Z-birch-a: invalid: clean.dropped_draws failed in pass 1; clean.pipelines failed in pass 1.
- Left out, run 20261104T092000Z-birch-a: invalid: clean.pipelines failed in pass 2.
- Left out, run 20261104T094000Z-spruce-a: invalid: clean.pipelines failed in passes 1 and 2.

The unit is the runner build: the repeats of a build are summed up by their median and never ranked against each other. The metric is the mean of the zones' frame rates (each zone the same weight).

A lead is called only when the leader's mean of zones is at least 3 % above the runner-up's and the runner-up's median frame time is at least 3 % longer than the leader's; when the repeats of a build spread more than that, their spread is the noise to clear instead. Identical runs differ by a few percent in a zone's mean frame rate, and a single long freeze moves the mean but not the median. Lows, high percentiles, stutter counts and the pooled frame rate are shown as information and never decide who is fastest.

## Ranking

| # | Runner build | Mean of zones (fps) | Runs used | Spread | vs leader | Median frame time (ms) | 1 % low (fps) | Pooled fps (information) |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | alder v1.0.0 (release, exe 0a0a0a0a) | 39.23 | 1 of 1 | not known (one run) | leader | 25.38 | 23.54 | 38.84 |
| 2 | Birch v2.0.0 (release, exe 0b0b0b0b) | 31.53 | 1 of 3 | not known (one run) | -19.6 % | 31.79 | 18.92 | 31.21 |
| - | spruce v3.0.0 (release, exe 0c0c0c0c) | - | 0 of 1 | not known (one run) | not ranked | - | - | - |

## Zones

Mean FPS of each zone, the median of the build's repeats; higher is better.

| Zone | alder v1.0.0 (release, exe 0a0a0a0a) | Birch v2.0.0 (release, exe 0b0b0b0b) | spruce v3.0.0 (release, exe 0c0c0c0c) | Lead |
| --- | --- | --- | --- | --- |
| 1 island-road | 42.57 | 33.00 | - | alder, +29.0 % over Birch |
| 2 downtown | 35.89 | 30.05 | - | alder, +19.4 % over Birch |

## Can these builds be compared?

- The same in every run (blocking): route: virage-reference (fingerprint a1b2c3d4e5f6); zones: 1, 2; preset: a (sha256 pra); title temporal AA: 1; save: 5a7e00000001; profile container: v8 (sha256 c0c0c0c0c0c0); hook: shvi; graphics card: Example GPU; graphics driver: 100.00; display: 3840x2160@60; power: on mains, power plan Balanced; lid: open; drawn over the picture: nothing; frame source: PresentMon 2.6.1, v1 metrics, start of the Present call, swap chain with the most presents; frame generation: as the preset sets it; game settings in force: the pins and the Series X values.
- The same in every run (caveat): warm state: warm lap; hook build: hook pack 1; plugin build: hook pack 1; runner rights: standard (medium integrity); tool version: 0.1.0.
- Information: runner build: v1.0.0 (release, exe 0a0a0a0a); v2.0.0 (release, exe 0b0b0b0b); save kind: own; graphics vendor verified: nvidia.
- Not recorded in any run, so not compared: weather, frames shown.

## Runs

| Run | Column | Runner build | Repeat | Verdict | Used | Mean of zones | Pooled fps | Median frame time (ms) | 1 % low |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 20261104T090000Z-alder-a | alder | alder v1.0.0 (release, exe 0a0a0a0a) | 1 | VALID | yes | 39.23 | 38.84 | 25.38 | 23.54 |
| 20261104T091000Z-birch-a | birch #1 | Birch v2.0.0 (release, exe 0b0b0b0b) | 1 | INVALID | no | 31.47 | 31.16 | 31.80 | 18.88 |
| 20261104T092000Z-birch-a | birch #2 | Birch v2.0.0 (release, exe 0b0b0b0b) | 2 | INVALID | no | 31.58 | 31.26 | 31.80 | 18.95 |
| 20261104T093000Z-birch-a | birch #3 | Birch v2.0.0 (release, exe 0b0b0b0b) | 3 | VALID | yes | 31.53 | 31.21 | 31.79 | 18.92 |
| 20261104T094000Z-spruce-a | spruce | spruce v3.0.0 (release, exe 0c0c0c0c) | 1 | INVALID | no | 27.81 | 27.53 | 35.02 | 16.69 |

## The game's own settings

The settings the presets pin in the game itself, the game's start values, the game's settings file the run could load, and the settings profile container. 'unproven' means the run's files do not show the value.

|  | alder | birch #1 | birch #2 | birch #3 | spruce |
| --- | --- | --- | --- | --- | --- |
| Title's start values | not shown | not shown | not shown | not shown | not shown |
| settings.xml the title could load | none | none | none | none | none |
| Settings profile container | v8 (sha256 c0c0c0c0c0c0) | v8 (sha256 c0c0c0c0c0c0) | v8 (sha256 c0c0c0c0c0c0) | v8 (sha256 c0c0c0c0c0c0) | v8 (sha256 c0c0c0c0c0c0) |
| check title.settings | - | - | - | - | - |
| check title.console_preset | - | - | - | - | - |
| check title.settings_file | pass | pass | pass | pass | pass |
| check title.profile_container | - | - | - | - | - |

## How the frames reached the screen

|  | alder | birch #1 | birch #2 | birch #3 | spruce |
| --- | --- | --- | --- | --- | --- |
| Present mode | Hardware: Independent Flip | Hardware: Independent Flip | Hardware: Independent Flip | Hardware: Independent Flip | Hardware: Independent Flip |

## Validity of each run

- **alder** (20261104T090000Z-alder-a): VALID
- **birch #1** (20261104T091000Z-birch-a): INVALID
  - 2 check(s) failed: The runner left parts of the picture out during the measured lap, which makes it look faster than it is. The game was still building shaders during the measured lap, which changes the frame times.
- **birch #2** (20261104T092000Z-birch-a): INVALID
  - 1 check(s) failed: The game was still building shaders during the measured lap, which changes the frame times.
- **birch #3** (20261104T093000Z-birch-a): VALID
- **spruce** (20261104T094000Z-spruce-a): INVALID
  - 2 check(s) failed: The game was still building shaders during the measured lap, which changes the frame times.
