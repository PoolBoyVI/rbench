# The first supervised runs

rbench has been tested without the game: every test file, runs with a stand-in runner and synthetic frames, and dry
runs that prepare everything and start nothing. Two parts have never run inside a real runner: rbench's own proxy DLL
(starting the script hook, and its virtual controller that presses buttons) and the PresentMon capture of a real
runner. Short test flights by hand on this PC showed that the hook, the plugin and the flight work in all three
source runners when the hook is started from a DLL beside the runner, and that the runner's own scripted-input file
gets the game into the world.

These steps take the tool from there to a first comparison, one thing at a time, so that a failure points at one
part. Stay at the PC during each run: the game runs full-screen and you are the only one who sees the screen.

In the commands, `bench.py` stands for `python -I C:\bench\rbench\bench.py`, run from an elevated PowerShell
("Run as administrator"). The run folders are in `C:\bench\runs` (the `work_dir` of the configuration).

## 0. Before the first run

1. Close the game, every runner and Kelvaroq's window. No build (cargo, rustc) may run.
2. Plug the PC in. Keep the power plan and the display mode as they are for all the runs you want to compare.
3. **Keep the laptop's lid open (or a screen connected) and the display on for every run**, and do not close the lid
   while a run is going. Setting the lid close action to "do nothing" is not enough.

   Why: on 2026-12-15 two vodka runs of zone 1 were made with the lid closed and no other screen. Everything else
   went well (hook ready, the game in the world, the flight complete, exit code 0), but PresentMon wrote no capture
   file, although it ended with code 0, lost no event and wrote about 8,000 and 10,600 trace buffers: it creates its
   file with the first row, and no row came. The runner did draw and present (its log reported about 40 to 47 frames
   a second during the flight), and Windows still reported the console display as on. During the second run two more
   PresentMon sessions of 300 s, one for all processes and one for vodka.exe, recorded nothing either, not even the
   desktop compositor, while with the lid open on 2026-12-14 PresentMon recorded rows of vodka, Kovak and the
   compositor on this PC. The cause, that with the lid closed and no other screen no frame is shown anywhere and so
   PresentMon has nothing to record, is **inferred** from those runs; it has not yet been proven by the same run with
   the lid open. A closed laptop also cools differently from an open one, so its runs would not be comparable with
   lid-open runs anyway.

   rbench therefore reads the lid, the console display and the active displays. `doctor` and a real run FAIL (exit
   code 4, nothing started) when the lid is closed and no other screen is active, or Windows has switched the display
   off (also when both: with the lid closed, waking the display shows nothing); a dry run only warns. They WARN when
   the lid is closed with an external screen active (the picture goes there, but keep the lid the same for every run
   you compare), when the lid is closed and the active displays cannot be read (the cooling differs in any case), or
   when the display is dimmed, and say `note` when it cannot be told otherwise (a desktop has no lid switch and is
   judged by its display alone). Every run records the state at its start and at its end (`run.json`,
   `display_state`); a run whose frames could not be seen gets the flag `display_not_shown` and is INVALID (check
   `run.display`), and one whose lid was opened or closed during the run gets the flag `lid_changed` and a warning.
   The comparison treats the lid as a condition: runs with the lid open and closed are not ranked against each other.
4. In Kelvaroq's settings for its benchmark, switch on **"Pure measure (no performance panel)"**. Otherwise Kelvaroq
   draws its panel over the measured pictures and its runs are not ranked against the others.
5. Check:

   ```
   bench.py doctor
   ```

   The last line must be `result: ready for a run`. `[note] first-start-...` lines are expected: the first start of a
   runner from its private copy is slow (section 2). If a `[FAIL]` line names missing files, run `bench.py setup`.
   The line `[ok  ] display: lid open, display on: internal panel ...` (or your screen) must be there; `[FAIL]
   display` means the lid is closed with no other screen, or the display is off (step 3).

6. Dry runs, which start nothing:

   ```
   bench.py run vodka --dry-run
   bench.py run kelvaroq --dry-run
   ```

   The vodka dry run ends with `dry run: nothing is started`, the command line
   `...\hosts\vodka-shvi\vodka.exe run <game exe> --execute --console series-x` and the list of variables the runner
   would get. The Kelvaroq dry run prints its command line (ending in `--shots off --json`), asks Kelvaroq for its plan
   without playing anything, and must say `Kelvaroq's plan holds every --set value`. Each dry run leaves a run folder
   with status `prepared` and the flag `dry_run`; the source runner's one holds a copy of the settings profile
   container. Delete those folders when you no longer need them.

## 1. One zone in vodka, with the default input

```
bench.py run vodka --zones 1 --label "first live run"
```

This is the first time rbench's proxy starts the hook and presses the buttons inside a real runner. Watch the
console:

| Line | Meaning |
| --- | --- |
| `capture started for vodka.exe` | PresentMon runs |
| `runner started: process ...` and then `hook ready (shvi)` within seconds | the proxy started the hook and the plugin loaded |
| `runner window found and brought to the front` | the window rbench sends its close message to at the end |
| `waiting for the game to reach the world: ... s since the start` | normal; on the first start of a host the runner prepares its shaders while the game waits (minutes) |
| `plugin anchored: the game is in the world (N accept(s) sent)` | the accept presses got the game into the save |
| `pass 1 zone 1 island-road: started`, `teleport`, `warm-up`, `flight started`, `quarter`, `half`, `three quarters`, `flight finished (60.0x s)` | the flight |
| `session finished`, `close message posted to the runner's window`, `runner ended with exit code 0` | the end |
| `capture stopped`, `results.json written`, `checks.json written`, `report.md written` | the analysis |
| `run ...: complete; mean of the zones' fps ... ; verdict ...` | the result |

The files that show each part in the run folder:

- `proxy.log`: `hook: calling shvi_core_start`, then `hook: shvi_core_start returned 0 after ... ms`; `keys: following
  ...\keys.txt`; then `keys: down` and `keys: up` lines for each press.
- `shvi\shvi.log`: `(runner start)`, `plugin benchmark_flyover.asi: load returned 0`, `ready: 1 plugin(s)`, later
  `game-ready gate open: plugins run`.
- `scenario.jsonl`: ten lines, from `anchor` to `finish session`.
- `presentmon-frames.csv`: one row per frame; `presentmon-frames.stderr.txt` should be empty.
- `report.md`: the verdict and every check that did not pass, with the line it was decided on.

If the game stays at its first screen (no `plugin anchored` line, `proxy.log` shows `keys: down` lines, and the
game shows its "press a button" screen), stop the run with Ctrl+C and use the runner's own scripted-input file, which
is proven to work:

```
bench.py run vodka --zones 1 --input script --label "first live run, script input"
```

If `--input script` is needed, keep it for every source-runner run, and say so when reporting the results.

## 2. One zone in Kovak and yotikz

```
bench.py run kovak --zones 1
bench.py run yotikz --zones 1
```

The first start of a host prepares the runner's shaders again while the game waits at its loading screen: about 3
to 4 minutes with a warm shader cache; much longer with a cold one (the deadline is 10 minutes for vodka and Kovak, 20
for yotikz). `runner.log` shows `(N being made)` counting down meanwhile. Later starts of the same host are faster.

## 3. One zone in Kelvaroq

```
bench.py run kelvaroq --zones 1
```

Kelvaroq plays a short job of two games (and an unmeasured throwaway game first if its own counter asks for one).
The console shows `kelvaroq: route matrix: ...`, `kelvaroq: engine process <id>` for each game, `imported game:
step-1, ...` and the number of files imported. Check in the run folder:

- `kelvaroq\bench-settings.json`: `"pure": true` (the panel was off). With `false` the run has the flag
  `kelvaroq_panel_shown`: switch "Pure measure" on and run again.
- `kelvaroq\session.log` or `kelvaroq\session-previous.log` (whichever names `step-1` in its `settings.ini` line):
  `... options set: ...` listing the six pinned keys, and `the title's first settings apply: ours put in: ...
  grass_lod 1 (the title's 1), ...`. The check `title.settings` passes when they are there.
- `report.md`: `run.kelvaroq_own_status` passes (Kelvaroq accepted its own game), the capture took the rows of
  `kelvaroq-engine.exe`, and the cross-check of our frames against the engine's own says they agree.

`title.file_applied` answers `unknown` and `title.temporal_aa` warns; sections 4 and 5 settle both.

## 4. Does the game apply a settings file? (two short vodka runs)

Kelvaroq's launcher puts its profile's settings file, written on Series S, into every Kelvaroq run. Whether the game
applies such a file after its first settings apply decides whether Kelvaroq's runs render with the pinned and Series X
values. Two runs of vodka with the preset `settings-probe` answer it. The preset leaves the frame rate out of
`settings.ini` and gives it at the launch instead, so that the runner logs, for each settings block the game applies,
`frame rate     the title's settings held a cap of N frames a second: made 60 (LARP_FRAME_RATE)`. N shows whose value
the game held: 30 is its own start value, any other number came from a file. A launch variable joins the runner's
shader cache identity, so the first of these runs may prepare its shaders again.

**Part 1: a settings file written on Series X, with its frame-rate limit changed to 40.** On this PC that file is
`C:\bench\scratch\parity\exp\E1a-seriesx-cap40-settings.xml` (a fresh Series X profile's settings file with
`frameRateLimit` 40).

```
bench.py run vodka --preset settings-probe --zones 1 --settings-xml C:\bench\scratch\parity\exp\E1a-seriesx-cap40-settings.xml --label "settings file, part 1"
findstr /C:"held a cap" C:\bench\runs\<run id>\runner.log
```

- Only `held a cap of 30`: the game does not apply the file.
- `held a cap of 30` and then `held a cap of 40`: the game reads the file and applies it.
- Anything else: note it; it is not one of the expected answers.

**Part 2: Kelvaroq's own profile file, written on Series S** (`frameRateLimit` 1000). On this PC it is
`%LOCALAPPDATA%\Kelvaroq\profiles\d161bfa12d0a\data\7952987A\storage\settings\settings.xml`; rbench only copies it.
In PowerShell:

```
bench.py run vodka --preset settings-probe --zones 1 --settings-xml "$env:LOCALAPPDATA\Kelvaroq\profiles\d161bfa12d0a\data\7952987A\storage\settings\settings.xml" --label "settings file, part 2"
findstr /C:"held a cap" C:\bench\runs\<run id>\runner.log
```

- `held a cap of 1000`: the game takes a file written on Series S.
- No such line, while part 1 showed 40: the game refuses another console's file.

Both runs carry the flag `settings_xml_given` and are not runs to compare. Enter the answers in
`rbench\gamesettings.py`:

| Part 1 | Part 2 | Enter |
| --- | --- | --- |
| only 30 | (any) | `TITLE_APPLIES_SETTINGS_XML = False` |
| 30, then 40 | no 1000 | `TITLE_APPLIES_SETTINGS_XML = True`, `TITLE_TAKES_OTHER_CONSOLE_XML = False` |
| 30, then 40 | 1000 | `TITLE_APPLIES_SETTINGS_XML = True`, `TITLE_TAKES_OTHER_CONSOLE_XML = True` |

Then `bench.py summarize <the Kelvaroq run of section 3>`. In the first two cases `title.file_applied` passes and
Kelvaroq's game settings count as proven. In the third, the Series S file is in force wherever Kelvaroq does not
write its pinned values again at each settings apply, and Kelvaroq's runs stay unranked: the pins would then have to
reach the game another way (for example a Kelvaroq profile whose settings file holds the Series X values).

## 5. Does the temporal anti-aliasing field matter? (four vodka runs)

Kelvaroq's engine gives the game's temporal anti-aliasing field 1; the source runners keep the game's own 2 under
presets `a` and `b`. Preset `a-taa1` sets 1 in all four runners. To see whether the value changes the work, alternate:

```
bench.py run vodka --zones 1,2 --preset a --label "taa A/B 1"
bench.py run vodka --zones 1,2 --preset a-taa1 --label "taa A/B 2"
bench.py run vodka --zones 1,2 --preset a --label "taa A/B 3"
bench.py run vodka --zones 1,2 --preset a-taa1 --label "taa A/B 4"
bench.py compare <the four run folders> --out C:\bench\taa-ab.md
```

The comparison names no fastest run (the presets differ), but shows the figures side by side. Check also that
`title.temporal_aa` passes in all four and that the `a-taa1` runs show `taa 1 (the title's 2)` among the values put in
(`runner.log`, line `the title's first settings apply`). If the difference between `a` and `a-taa1` is within the
difference between the two `a` runs, the field does not matter for speed. Either way, compare all four runners under
`a-taa1`, where the field is the same in all of them; compare the three source runners under `a` as well if you want
the game's own value.

## 6. The comparison

When sections 1 to 5 went well, fly the whole route in each runner, one after another, without other work on the
PC:

```
bench.py run vodka --preset a-taa1
bench.py run kovak --preset a-taa1
bench.py run yotikz --preset a-taa1
bench.py run kelvaroq --preset a-taa1
bench.py compare --latest --preset a-taa1 --out C:\bench\compare-a-taa1.md
```

A run of all six zones takes about 10 minutes plus the start; Kelvaroq's job of two games about 20 minutes. For
a result you can trust, make each run twice, ideally in a different order the second time, and look at the spread
between a runner's two runs before reading the leads.

## When a step fails

| What you see | Where to look | What to try |
| --- | --- | --- |
| `refused at preflight`, exit code 4 | the `[FAIL]` lines above it | elevated console; close the runner, the game or the build that is named; `bench.py setup` for missing files; `bench.py stop` for a lock of a run that died |
| `[FAIL] display`, or a run without `presentmon-frames.csv` whose report says the lid was closed | `run.json` `display_state`, check `run.display` | open the lid (or connect a screen), wake the display, and run again; such a run measures nothing (section 0, step 3) |
| `hook_timeout` or `hook_inert` | `proxy.log` (`hook: no such file`, `not loaded`, `no export`, or `returned` with a number other than 0) and `shvi\shvi.log` (`staying inert` and its reason) | `bench.py setup --force`; then `--provider vise`, which loads the plugin through VISE (it uses `--input script`) |
| `startup_timeout`: no `plugin anchored` line | `runner.log`: is `(N being made)` still counting down? `proxy.log`: are there `keys: down` lines? | a first start with a cold cache may need longer: start the runner once by hand and run again; if the game waited at its first screen, `--input script` |
| the game shows its first-run setup (terms, brightness) | `run.json` `profile_container`, `bench.py doctor` line `profile` | stop the run (Ctrl+C); set `profile_container` in the configuration to a played data folder and run `bench.py setup` |
| `runner_exited` or `runner_stalled` | the end of `runner.log` | note the last lines; run again once; report the runner's error |
| `foreign_process` | the console line names the program | someone started a runner or Kelvaroq during the run: run again |
| `capture.*` checks fail | `presentmon-frames.stderr.txt`, `report.md` section "Frame capture" | run from an elevated console; make sure no other PresentMon or capture tool runs; `bench.py stop` ends a capture a crashed run left |
| `camera.track` or `camera.timing` fails | `report.md`, `p<n>-flight-camera.csv` | the runner's window was not in front, or a long freeze: run again with the PC otherwise idle |
| `clean.pipelines` fails in a measured pass | `runner.log` lines with `being made` inside the flight | the runner was still preparing shaders: run again, or use `--warm` |
| `cap.frame_interval_share` warns | `report.md`, "How the frames reached the screen" | the 60 fps limit held that zone: the runner is faster there than the figure says |
| `run.kelvaroq_own_status` fails | `kelvaroq\results.json` `status` and `failure` | Kelvaroq rejected its own game (a freeze, stalled pictures): run again |
| Kelvaroq refuses to start (`kelvaroq_not_ready`) | the console line gives Kelvaroq's reason | close Kelvaroq's window; let a shader preparation finish; wait until no game runs |
| a run does not stop, or the console was closed | `bench.py stop` from a second elevated console | it names what is still running; for Kelvaroq, press Escape in the game's window |

## Reporting

For each run, `report.md` holds everything needed to discuss it. When a part of the tool did not work, add the run
folder's `harness.log`, `proxy.log`, `shvi\shvi.log` and the last hundred lines of `runner.log`. Do not share the
`data\` folder of a run: it holds a copy of the player's settings profile container.
