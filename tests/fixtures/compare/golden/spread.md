# Comparison of 6 runs

## Result

Lead: no lead: repeats of alder spread 5.0 %.

- Warning: repeats of alder spread 5.0 %.
- Zone 1 island-road: no lead: repeats of alder spread 4.8 %.
- Zone 2 downtown: no lead: repeats of alder spread 5.3 %.

The unit is the runner build: the repeats of a build are summed up by their median and never ranked against each other. The metric is the mean of the zones' frame rates (each zone the same weight).

A lead is called only when the leader's mean of zones is at least 3 % above the runner-up's and the runner-up's median frame time is at least 3 % longer than the leader's; when the repeats of a build spread more than that, their spread is the noise to clear instead. Identical runs differ by a few percent in a zone's mean frame rate, and a single long freeze moves the mean but not the median. Lows, high percentiles, stutter counts and the pooled frame rate are shown as information and never decide who is fastest.

## Ranking

| # | Runner build | Mean of zones (fps) | Runs used | Spread | vs leader | Median frame time (ms) | 1 % low (fps) | Pooled fps (information) |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | alder v1.0.0 (release, exe 0a0a0a0a) | 40.00 | 3 of 3 | 5.00 % | leader | 25.10 | 24.00 | 39.60 |
| 2 | Birch v2.0.0 (release, exe 0b0b0b0b) | 38.50 | 3 of 3 | 0.52 % | -3.8 % | 26.40 | 23.10 | 38.12 |

## Zones

Mean FPS of each zone, the median of the build's repeats; higher is better.

| Zone | alder v1.0.0 (release, exe 0a0a0a0a) | Birch v2.0.0 (release, exe 0b0b0b0b) | Lead |
| --- | --- | --- | --- |
| 1 island-road | 42.00 | 40.50 | no lead: repeats of alder spread 4.8 % |
| 2 downtown | 38.00 | 36.50 | no lead: repeats of alder spread 5.3 % |

## Can these builds be compared?

- The same in every run (blocking): route: virage-reference (fingerprint a1b2c3d4e5f6); zones: 1, 2; preset: a (sha256 pra); title temporal AA: 1; save: 5a7e00000001; profile container: v8 (sha256 c0c0c0c0c0c0); hook: shvi; graphics card: Example GPU; graphics driver: 100.00; display: 3840x2160@60; power: on mains, power plan Balanced; lid: open; drawn over the picture: nothing; frame source: PresentMon 2.6.1, v1 metrics, start of the Present call, swap chain with the most presents; frame generation: as the preset sets it; game settings in force: the pins and the Series X values.
- The same in every run (caveat): warm state: warm lap; hook build: hook pack 1; plugin build: hook pack 1; runner rights: standard (medium integrity); tool version: 0.1.0.
- Information: runner build: v1.0.0 (release, exe 0a0a0a0a); v2.0.0 (release, exe 0b0b0b0b); save kind: own; graphics vendor verified: nvidia.
- Not recorded in any run, so not compared: weather, frames shown.

## Runs

| Run | Column | Runner build | Repeat | Verdict | Used | Mean of zones | Pooled fps | Median frame time (ms) | 1 % low |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 20261103T090000Z-alder-a | alder #1 | alder v1.0.0 (release, exe 0a0a0a0a) | 1 | VALID | yes | 39.00 | 38.61 | 25.00 | 23.40 |
| 20261103T091000Z-alder-a | alder #2 | alder v1.0.0 (release, exe 0a0a0a0a) | 2 | VALID | yes | 40.00 | 39.60 | 25.10 | 24.00 |
| 20261103T092000Z-alder-a | alder #3 | alder v1.0.0 (release, exe 0a0a0a0a) | 3 | VALID | yes | 41.00 | 40.59 | 25.20 | 24.60 |
| 20261103T093000Z-birch-a | birch #1 | Birch v2.0.0 (release, exe 0b0b0b0b) | 1 | VALID | yes | 38.40 | 38.02 | 26.30 | 23.04 |
| 20261103T094000Z-birch-a | birch #2 | Birch v2.0.0 (release, exe 0b0b0b0b) | 2 | VALID | yes | 38.50 | 38.12 | 26.40 | 23.10 |
| 20261103T095000Z-birch-a | birch #3 | Birch v2.0.0 (release, exe 0b0b0b0b) | 3 | VALID | yes | 38.60 | 38.21 | 26.50 | 23.16 |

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

- **alder #1** (20261103T090000Z-alder-a): VALID
- **alder #2** (20261103T091000Z-alder-a): VALID
- **alder #3** (20261103T092000Z-alder-a): VALID
- **birch #1** (20261103T093000Z-birch-a): VALID
- **birch #2** (20261103T094000Z-birch-a): VALID
- **birch #3** (20261103T095000Z-birch-a): VALID
