# Comparison of 6 runs

## Result

Lead: alder leads Birch by 11.3 % in the mean of zones; Birch's median frame time is 10.9 % longer: beyond the 3 % noise rule.

- Zone 1 island-road: alder, +10.7 % over Birch.
- Zone 2 downtown: alder, +12.0 % over Birch.
- Left out, run 20261102T092000Z-alder-a: invalid: clean.pipelines failed in pass 2.

The unit is the runner build: the repeats of a build are summed up by their median and never ranked against each other. The metric is the mean of the zones' frame rates (each zone the same weight).

A lead is called only when the leader's mean of zones is at least 3 % above the runner-up's and the runner-up's median frame time is at least 3 % longer than the leader's; when the repeats of a build spread more than that, their spread is the noise to clear instead. Identical runs differ by a few percent in a zone's mean frame rate, and a single long freeze moves the mean but not the median. Lows, high percentiles, stutter counts and the pooled frame rate are shown as information and never decide who is fastest.

## Ranking

| # | Runner build | Mean of zones (fps) | Runs used | Spread | vs leader | Median frame time (ms) | 1 % low (fps) | Pooled fps (information) |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | alder v1.0.0 (release, exe 0a0a0a0a) | 40.30 | 2 of 3 | 1.49 % | leader | 24.70 | 24.18 | 39.90 |
| 2 | Birch v2.0.0 (release, exe 0b0b0b0b) | 36.20 | 3 of 3 | 1.10 % | -10.2 % | 27.40 | 21.72 | 35.84 |

## Zones

Mean FPS of each zone, the median of the build's repeats; higher is better.

| Zone | alder v1.0.0 (release, exe 0a0a0a0a) | Birch v2.0.0 (release, exe 0b0b0b0b) | Lead |
| --- | --- | --- | --- |
| 1 island-road | 42.30 | 38.20 | alder, +10.7 % over Birch |
| 2 downtown | 38.30 | 34.20 | alder, +12.0 % over Birch |

## Can these builds be compared?

- The same in every run (blocking): route: virage-reference (fingerprint a1b2c3d4e5f6); zones: 1, 2; preset: a (sha256 pra); title temporal AA: 1; save: 5a7e00000001; profile container: v8 (sha256 c0c0c0c0c0c0); hook: shvi; graphics card: Example GPU; graphics driver: 100.00; display: 3840x2160@60; power: on mains, power plan Balanced; lid: open; drawn over the picture: nothing; frame source: PresentMon 2.6.1, v1 metrics, start of the Present call, swap chain with the most presents; frame generation: as the preset sets it; game settings in force: the pins and the Series X values.
- The same in every run (caveat): warm state: warm lap; hook build: hook pack 1; plugin build: hook pack 1; runner rights: standard (medium integrity); tool version: 0.1.0.
- Information: runner build: v1.0.0 (release, exe 0a0a0a0a); v2.0.0 (release, exe 0b0b0b0b); save kind: own; graphics vendor verified: nvidia.
- Not recorded in any run, so not compared: weather, frames shown.

## Runs

| Run | Column | Runner build | Repeat | Verdict | Used | Mean of zones | Pooled fps | Median frame time (ms) | 1 % low |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 20261102T090000Z-alder-a | alder #1 | alder v1.0.0 (release, exe 0a0a0a0a) | 1 | VALID | yes | 40.00 | 39.60 | 24.60 | 24.00 |
| 20261102T091000Z-alder-a | alder #2 | alder v1.0.0 (release, exe 0a0a0a0a) | 2 | VALID | yes | 40.60 | 40.19 | 24.80 | 24.36 |
| 20261102T092000Z-alder-a | alder #3 | alder v1.0.0 (release, exe 0a0a0a0a) | 3 | INVALID | no | 46.00 | 45.54 | 21.00 | 27.60 |
| 20261102T093000Z-birch-a | birch #1 | Birch v2.0.0 (release, exe 0b0b0b0b) | 1 | VALID | yes | 36.00 | 35.64 | 27.20 | 21.60 |
| 20261102T094000Z-birch-a | birch #2 | Birch v2.0.0 (release, exe 0b0b0b0b) | 2 | VALID | yes | 36.40 | 36.04 | 27.60 | 21.84 |
| 20261102T095000Z-birch-a | birch #3 | Birch v2.0.0 (release, exe 0b0b0b0b) | 3 | VALID | yes | 36.20 | 35.84 | 27.40 | 21.72 |

## The game's own settings

The settings the presets pin in the game itself, the game's start values, the game's settings file the run could load, and the settings profile container. 'unproven' means the run's files do not show the value.

|  | alder #1 | alder #2 | alder #3 | birch #1 | birch #2 | birch #3 |
| --- | --- | --- | --- | --- | --- | --- |
| Title's start values | not shown | not shown | not shown | not shown | not shown | not shown |
| settings.xml the title could load | none | none | none | none | none | none |
| Settings profile container | v8 (sha256 c0c0c0c0c0c0) | v8 (sha256 c0c0c0c0c0c0) | v8 (sha256 c0c0c0c0c0c0) | v8 (sha256 c0c0c0c0c0c0) | v8 (sha256 c0c0c0c0c0c0) | v8 (sha256 c0c0c0c0c0c0) |
| check title.settings | - | - | - | - | - | - |
| check title.console_preset | - | - | - | - | - | - |
| check title.settings_file | pass | pass | pass | pass | pass | pass |
| check title.profile_container | - | - | - | - | - | - |

## How the frames reached the screen

|  | alder #1 | alder #2 | alder #3 | birch #1 | birch #2 | birch #3 |
| --- | --- | --- | --- | --- | --- | --- |
| Present mode | Hardware: Independent Flip | Hardware: Independent Flip | Hardware: Independent Flip | Hardware: Independent Flip | Hardware: Independent Flip | Hardware: Independent Flip |

## Validity of each run

- **alder #1** (20261102T090000Z-alder-a): VALID
- **alder #2** (20261102T091000Z-alder-a): VALID
- **alder #3** (20261102T092000Z-alder-a): INVALID
  - 1 check(s) failed: The game was still building shaders during the measured lap, which changes the frame times.
- **birch #1** (20261102T093000Z-birch-a): VALID
- **birch #2** (20261102T094000Z-birch-a): VALID
- **birch #3** (20261102T095000Z-birch-a): VALID
