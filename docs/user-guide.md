<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
# rbench user guide

This guide goes through rbench's window screen by screen, then the data folder, the command line and the
troubleshooting cases. The [README](../README.md) is the short version; [how rbench measures](method.md) explains the
flight, the figures, the checks and the comparison rules.

Contents: [The window](#the-window) · [Setup](#setup) · [Runners](#runners) · [Run](#run) · [Results](#results) ·
[Compare](#compare) · [Settings](#settings) · [About](#about) · [Your data](#your-data) ·
[The game must be on a screen](#the-game-must-be-on-a-screen) · [The launcher runner](#the-launcher-runner) ·
[Troubleshooting](#troubleshooting) · [Command line](#command-line) ·
[Portable data folder](#portable-data-folder-and-environment-variables)

## The window

rbench's window has eight tabs: **Home**, **Setup**, **Runners**, **Run**, **Results**, **Compare**, **Settings** and
**About**. The pill at the top right says what rbench is doing: "Ready", "Running 4/9" during a job, or "Setup
incomplete". Every status is shown with an icon and a word; every chart has a table view; the tabs and all controls
can be reached with the keyboard (Tab and the arrow keys).

**Home** shows what is ready for a benchmark (data folder, game file, graphics card, runtimes, hook pack, capture,
title profile, save), the latest comparison as bars, the most recent runs, your runners with update badges, and a
banner when a new rbench version exists. "New benchmark" opens the Run tab.

Long actions (downloads, builds, a data move, "Play once") run as tasks: a panel shows their progress, and Cancel
stops them. Only one benchmark job runs at a time, and no download or build runs during a benchmark.

Closing the window during a run asks "Stop the run and close?". When Windows logs off or shuts down during a run,
rbench stops the run in order (Windows shows "Stopping a benchmark run" for a moment) and marks it aborted.

## Setup

The setup wizard opens on the first start; afterwards the Setup tab shows the same nine steps with their state
(done, to do, optional). Finish is enabled when the required steps are done; "Mark setup as not done" opens the
wizard again on the next start.

1. **Welcome and data folder.** The prerequisites, where your data is kept, what rbench uses the network for (no
   telemetry), and the data folder check. A folder rbench runs in must be plain ASCII, without spaces, and short: a
   run folder at most 120 characters, a runner's host folder at most 150. The flight plugin reads its paths with
   ANSI functions and the classic path length limit, and PresentMon and the runners are only known to work with such
   paths. If the default `%LOCALAPPDATA%\rbench` breaks the rule (an account name with a space or an accent), rbench
   uses its 8.3 short form when the drive has 8.3 names and that form passes; otherwise "Choose another folder"
   proposes a folder such as `C:\rbench-data`, which rbench creates with access for you, SYSTEM and Administrators
   only. Runs are refused until a folder passes.
2. **Game file.** Pick the game's executable. rbench checks that it is a 64-bit program
   and that its image time stamp and size are those of the build the route was made for, and says which check
   failed otherwise. The path stays in your `settings.json`; rbench never writes next to the game.
3. **Runtimes.** rbench reads your graphics card from Windows. On NVIDIA cards it offers the Direct3D 12 Agility
   runtime 1.620.2, DLSS 310.9.16 and Streamline 2.14.16; on AMD and Intel cards only the Direct3D 12 runtime, with
   the note that rbench is tested on NVIDIA and that preset b is the default. Each item names its source, its licence
   (the DLSS licence is shown before the download) and its size. "Download" fetches them after your yes, checks each
   file's SHA-256 and signer, and stores them under `library\runtimes\`. Cancel stops the download and leaves no
   partial file. This step also sets the default preset (a on NVIDIA, b otherwise).
4. **Frame capture.** "Test capture" starts the capture helper (one administrator prompt) and asks it for its state:
   PresentMon 2.6.1, hash checked, signature valid. If you decline the prompt, the step says so and offers the test
   again.
5. **First runner.** Opens the Add-runner dialog ([Runners](#runners)). The step is done when one runner has a valid
   build. The launcher runner, when installed, is shown as already available.
6. **Title profile.** The game shows its terms and a brightness screen on its first start. rbench needs a settings
   profile in which you answered them, so that its runs start without those screens. The step lists the profiles it
   finds in your runners' data folders (newest first). None? "Play once" starts the chosen runner build normally (no
   hook, no plugin, no capture) in a fresh folder; accept the terms, set the brightness, quit the game, and rbench
   takes a copy (a snapshot). Your own folders are only read.
7. **Benchmark save.** The step lists the save slots of your runners' data folders and of earlier "Play once" folders,
   with title, date and version; autosaves are marked as a poor choice. Pick a **manual save made in free roam,
   outside a mission**: rbench snapshots the slot. No usable slot? "Play once to make a save" starts the runner with
   your profile already in place: play until free roam (the opening of the game can take a while), save manually in
   the pause menu, quit, and pick the new slot. Not far into the game yet? "Use the ready-made save" downloads one
   small save that loads straight into the open world (from the project's page on GitHub, checked against the hash
   rbench was built with); everyone who uses it starts from the same place. Have a save from somewhere else (another PC, a backup, one a friend
   gave you)? "Import a save from a folder": pick the folder that holds its `7952987A` folder (a folder or two
   around it is fine), then one of its slots; rbench keeps its own copy. When the launcher runner is installed, "Use the launcher runner's save" copies the launcher runner's
   bundled save instead. There is no Skip: a benchmark cannot start without a save.
8. **Flight check.** One run of zone 1 (about 3 minutes) with the runner you choose: the hook loads, the plugin is
   ready, the game reaches the world, zone 1 is flown and the camera stays on the route. A failure names the step,
   for example "load this save in the game: does it start in free roam outside a mission?". "Skip (not checked)" is
   allowed. The check's run is kept with the label "setup check".
9. **Done.** A summary, "Add more runners" and "Run a benchmark".

## Runners

One card per runner: its name and colour, where its builds come from (release, source, picked program), its current
build and version, its profile, its cache size, an update badge, and the NVIDIA profile state its last run reported.
Each card lists its builds. Every result names the exact build it was made with.

### Add a runner

"Add runner" opens a dialog with three tabs.

**Pick program.** Choose the runner's `.exe`. If the game is running, **Use a game that is running** lists the programs with a window and fills the path in for you; after adding it, close the game, because rbench starts it itself for each flight. rbench inspects the file without starting it: a 64-bit console program
that exports its Direct3D 12 version, imports the game-controller library rbench's proxy stands in for, and names its
environment-variable prefix. It finds the runner's shader folder (beside the program, or two folders up, as the runner
itself looks for it; otherwise it asks), and copies the program and the folders it needs into `library\runners\<id>\builds\exe-<hash>\`. The build is named
by the program's hash. If the original program changes later, rbench offers to add it as a new build.

**GitHub release.** Paste a repository address: `https://github.com/<owner>/<repo>`, with `.git`, `/releases` or
`/tree/<branch>` after it, or just `owner/repo`. "Look up" lists the releases (stable by default; "Include
pre-releases" for the others) with the Windows `.zip` rbench would use, its size and which checksums exist. The
confirm step names the repository, tag, date, file, size and licence. rbench then downloads from GitHub's hosts only,
checks the size and SHA-256 against GitHub's record and against a `SHA256SUMS.txt` or `.sha256` file of the release
when there is one, unpacks with checks against unsafe paths, finds the one runner program that passes the inspection,
and keeps the program, its shader and pipeline folders, its Direct3D 12 folder, its DLLs and its licences (never
launchers, installers or scripts). The build is named `rel-<tag>-<hash>`. Refused: a private or missing repository, a
repository blocked by a takedown (the reason and date are shown), a release with installers only, a checksum
mismatch.

**Build from source.** Paste a repository address and choose a ref: the newest release tag (default), the default
branch, or a tag, branch or commit you type; rbench resolves it to a commit first. The preflight checks git,
rustup and cargo, the Visual Studio 2022 Build Tools, the Windows SDK's `dxc.exe` and 5 GB of free disk; a missing tool
is named with its official installer, which you install yourself. The confirm step shows the exact commands:

```
git clone --filter=blob:none --no-checkout https://github.com/<owner>/<repo>.git <runner>\source
git -C <runner>\source checkout --force --detach <commit>
rustup toolchain install <channel> --profile minimal --target x86_64-pc-windows-msvc   (only when missing)
cargo fetch --locked
cargo build --release --locked --offline -p <package> --target x86_64-pc-windows-msvc
```

The build sets `RUSTFLAGS=-C target-cpu=x86-64-v3`, full link-time optimisation, the runner's build id
(`<commit>-<time>`) and its own target folder, and removes inherited runner variables. git, rustup and cargo reach
GitHub, `static.rust-lang.org` and `crates.io` themselves. The build runs with your rights in a job object; the log
streams into the dialog and into the runner's `logs\` folder; Cancel ends the whole build. Nothing enters the library
unless the program passes the inspection, carries the build id that was set, and its files are complete. The build is
named `src-<commit>-<flags>`. A failure is explained in plain words: linker missing (install the Build Tools), DXC
missing (Windows SDK), the lock file refused, a compile error at that commit, disk full, a file blocked by an
antivirus program.

### Profiles

rbench recognises a runner by its program, never by the name you give it, and picks a profile: which settings the
runner understands, which log lines prove the preset, how long its start may take. The known profiles are `vodka`,
`kovak` and `yotikz`. Any other runner of the same family gets `larp-generic`: the detected prefix, the shared log
lines, and the preset's settings checked against the program's own strings; its results say "generic profile", and
checks that need a runner's own log lines answer `unknown`. A program that does not export its Direct3D 12 version,
does not import the controller library or has no prefix is refused with the reason.

### Builds and actions

- **Update** (release) adds the newest release as a new build; the old build stays. **Rebuild** (source) builds the
  newest commit of the ref, reusing the build folder. rbench checks for updates at most every 6 hours, never during a
  run, and never installs one by itself; when a publisher replaces a release's file under the same tag, the next
  update is a new build with a warning.
- **Set default** picks the build a run uses when you do not choose one.
- **Rename** changes the name shown everywhere; runs keep the runner's id (a short ASCII name made when it was added).
- **Remove build** and **Remove runner** move the folders to the Recycle Bin; runs made with them keep their results.
- **Clear cache** moves the runner's shader cache to the Recycle Bin; the next start of each build is slow again
  while the runner rebuilds it.
- **Apply NVIDIA profile** (NVIDIA cards): runners started with standard rights do not write NVIDIA's shader-heap
  driver profile. This action runs the build's own `nvprofile` command once with administrator rights (one prompt)
  and says what it did: set, nothing to do, failed, or needs administrator rights.
- **Play once** starts the build normally, for a profile or a save.
- **Open folder** opens the runner's library folder in Explorer.

## Run

### Before start

- **Runners and builds**: tick the runners, and the build of each.
- **Preset**: `a` (4K output, DLSS Quality, the default on NVIDIA), `b` (4K output, the title's own upscaler, the
  default elsewhere), `a-taa1` (preset a with the title's temporal anti-aliasing field at 1 everywhere).
- **Zones**: 1 to 6. All six take 449 seconds of flight; zone 1 alone is a short check.
- **Repeats per runner**: 3 by default. The comparison takes the median of a build's valid repeats, and their spread
  is the noise a lead must clear.
- **Warm lap before measuring**: on by default. Without it, runs often fail `clean.pipelines`.
- **Run order**: interleaved (each runner once, then again) or grouped by runner.
- **Compare with the launcher runner on equal terms**: shown when the launcher runner is ticked; on by default. See [The launcher runner](#the-launcher-runner).
- **Label** (optional): free text stored with every run of the job.
- **Advanced**: the flight hook (hook pack, the default, or the VISE fallback once downloaded) and the input
  (virtual controller, the default, or the runner's flight script).

The plan below the choices lists the runs in order, a time estimate and the preflight of each runner: game file, work
folder, title profile, benchmark save, hook pack, frame capture, runner build and its host folder, graphics vendor,
display on and shown, no game, runner or build running, no other run holding the data folder. The estimate takes
each build's last measured start-up, 1,145 seconds per six-zone run with the warm lap, and more for the first start of
a build that never ran (its runner prepares its shaders first).

### Running

One administrator prompt appears for the capture helper if this app session has none yet. Then for each run: the run
folder is prepared, the capture starts, the runner starts, rbench presses accept until the game is in the world,
then flies each zone (teleport, 14 seconds of warm-up, the flight), with the zone timer and the runner's warning lines
on screen. Do not touch the mouse or keyboard, and keep the game on a screen. Frame rates appear when the run ends:
PresentMon's file is locked while it records.

**Stop** asks for a confirmation, then closes the runner's window, waits up to 20 seconds, stops the capture and marks
the run aborted; the remaining runs are skipped. **Force stop** appears 60 seconds after Stop and ends the runner at
once. rbench also aborts a run by itself when the game or another runner is started on the PC.

### Finished

Each run with its verdict, the mean of zones and links to its page; "Compare these runs" opens them in Compare.

### Timed run: any runner, played by hand

Below the job form. A timed run records a game that is **already running** for a fixed time while you play. rbench
starts nothing and puts nothing into the game: no hook pack, no route, no save and no settings. It therefore works
with every runner, also one rbench cannot fly.

1. Start the game the way you always do and play until you are where you want to measure.
2. In rbench pick the **program to record** (the programs that have a window are listed; "Look again" reads the
   list anew), name the **scene** you are going to play (a suggestion or your own name), and choose how long to
   record (60 seconds unless you change it) and the countdown.
3. Press **Start the countdown** and go back to the game. A tone marks the start of the recording and a second
   tone its end. Keep the game in front until the second tone. Cancel on the task's panel stops it.

The run appears in Results like any other, with its verdict, figures and charts; its preset reads "timed" and its
zone is the scene's name. The checks of a timed run are about the recording only: it lasted the seconds asked for,
the program was still running at the end and in front (after the first three seconds, at least nine looks in ten),
no frame was so long that the game stood still (a load or a pause), the frames reached the screen the same way
throughout (switching to another window changes that and gives a warning), and the capture is whole. When no
sound could be played on the PC, the run says so: watch the clock then.

A timed run's page also has a card **Smoothness and memory**: the stutters (frames more than twice as long as the
recording's median frame, and more than 4 ms longer), the frames over 16.7, 33.3, 50 and 100 ms, the share of time
lost beyond the 60 fps budget, and the peak of the game's own RAM and video memory, read once a second.

What to keep in mind:

- A scene played by hand is not repeated exactly, so two timed runs agree less well than two flights. Play the
  same stretch the same way, and repeat it a few times.
- rbench does not set or check the game's settings in a timed run. Set the same resolution, upscaler and options
  yourself before you compare.
- Compare shows timed runs together only when they name the same scene and the same length; a timed run is never
  ranked against a flight.

#### A report for the PortWatch Lab

The PortWatch Lab is a community tracker that collects players' test reports. rbench sends nothing to it; it only
prepares what its "Report a test" form asks for, and you fill in and send the form yourself.

- On the timed-run card, switch on **I play to the PortWatch Lab's testing standard** and name the upscaler you
  use. The card shows the Lab's rule (a 4K output rendered at 1440p through an upscaler on Quality, ray tracing on,
  no frame generation, no driver upscaling). You set this in the game yourself: rbench records that you said so
  and cannot check it. Such a run records 120 seconds unless you choose otherwise, and at least 70, because the
  Lab reads a frame-time log only from a full minute of frames.
- The run's page then has a card **Report for the PortWatch Lab** with the numbers to type into the form (average,
  lowest and highest frame rate, the 1% low as the Lab works it out, the game's peak RAM) and what stands in the
  way, if anything (too short, a frame of 5 seconds or more, an invalid run, a desktop that was not 3840x2160).
- **Save the frame-time log** writes `<run>-lab-frames.csv`: the recorded frames in PresentMon's column names, with
  the program's file name and nothing else of your PC. Pick that file in the Lab's form; its server works the
  frame rates out again from it, and one recording backs one report.
- The Lab also asks for a 4K screenshot with a frame-rate overlay, which is yours to add. Video memory is shown
  when Windows reports it for the game; if not, read it from an overlay or Task Manager.

The card also appears on a timed run started without the switch, with a note to send it only if you played by the
rule.

## Results

The history lists every run on this PC: date (UTC), runner, build, preset, zones, label, verdict and mean of zones,
with filters for runner, preset and verdict and a label search.

A run's page shows:

- the **figures**: mean of zones, 1 % low, median frame time, p99, frames over 100 ms, worst frame;
- the **verdict** with the counts of passed, warned and failed checks, and every check that did not pass, in plain
  words with what it expected, what it found and where;
- the **zone table**, a **frame-time chart** per zone (mean and worst per short time slice, with the long frames
  marked) and a **frame-time histogram**;
- the **conditions** the run was made under, each with its class for comparisons (blocking, caveat, information);
- the **capture** (how PresentMon ran) and the run's **files**.

Actions: Add to comparison; Edit label; Export (Markdown, CSV or JSON, without folder paths, user or machine name, the
game file's hash or the profile id); Show report (`report.md`); Open folder.

An invalid run is shown but never ranked. Most invalid runs can be avoided with the warm lap, or with a fresh start of
the PC when something else was busy.

## Compare

Ticked runs are compared; with none ticked, rbench takes the latest valid run of each runner ("Latest valid per
runner"). The rules are in [how rbench measures](method.md#9-comparing-runs); in short:

- **Banner.** "Comparable.", "Comparable, with caveats." or "Not comparable as a whole.", with the conditions in three
  groups: blocking differences (they stop a ranking), caveats (named beside the lead), information. "Show conditions"
  lists every field and its value per build.
- **Ranking.** One row per runner build: rank, runner, build, the median of its valid runs' mean of zones, valid runs
  out of all, repeat spread, the difference to the leader, the median frame time and the 1 % low. Builds that cannot
  be ranked with the others are outlined and listed with the reason.
- **Lead sentence**, for example "X leads Y by 6.1 % in the mean of zones; Y's median frame time is 5.8 % longer:
  beyond the 3 % noise rule", or "no lead: ... within the noise". A build whose repeats spread more than 3 % gets a
  warning; one valid run means its spread is not known.
- **Charts.** The mean of zones per build, the frame rate per zone (grouped bars) and the repeat spread (one dot per
  run; hollow for an invalid run or one left out). Each has a legend, a tooltip and a table view.
- **Include invalid runs** adds invalid runs to the medians (off by default). **Export report** writes the comparison
  as Markdown, CSV or JSON.

## Settings

Changes apply at once; nothing here is sent anywhere.

- **Folders**: the runs folder, the runner library and the snapshots, with their sizes and the path rule. "Move"
  moves the runs or the library to another folder after a confirm: rbench copies, verifies, and only then switches;
  Cancel or a failure changes nothing.
- **Frame capture**: the backend (Automatic; Helper, with the administrator prompt; Direct, when rbench itself runs
  as administrator), its state, PresentMon's version, signature and hash, and "Clean up" for a capture session an
  earlier run left open.
- **Runtimes, hook pack, VISE**: the state of each runtime with "Verify" and "Download again"; "Verify hook pack"
  checks every file of the bundled hook pack; "Download VISE" fetches the optional second hook (MIT) after a confirm.
- **Runs**: the default preset (or "by graphics card"), repeats, zones, order and warm lap; the launcher runner (Automatic or
  Off) and "Launcher runner parity by default".
- **Advanced**: the input method, the flight hook, and **runner rights**: "Standard rights" (the default) or "The
  app's rights". This matters only when rbench itself runs as administrator: then the default still starts runners
  with standard rights, so that results match a normal PC.
- **Updates**: "Check for rbench updates once a day (never during a run)" and "Check now"; the same switch covers the
  runner update checks. While rbench's releases are not code-signed, "Update" opens the release page, and you
  download and check the installer yourself.
- **Privacy and logs**: no telemetry; "Open logs" (`app.log`, `api.log`; the capture helper's `broker.log` is under
  `%ProgramData%\rbench\logs`); "Copy" diagnostics (versions and checks, without paths or names).

## About

rbench's version and licence (GPL-3.0-or-later), the link to the source code, the table of third-party components in
this installation (from the install's own record), the note on the hook pack's source zip, and "Show licence",
"Third-party notices" and "Copy diagnostics".

## Your data

`%LOCALAPPDATA%\rbench`, or the folders you chose:

```
settings.json                    your settings (rbench-settings-1)
runs\<time>-<runner>-<preset>\   one folder per run
jobs\<job>\                      job.json and events.jsonl of each job
library\                         library.json; runners\<id>\ with builds\, hosts\, cache\, source\, target\, logs\;
                                 runtimes\; downloads\
snapshots\saves\, profiles\      the copies of your save and your title profile; play\ for "Play once" folders
vendor\vise\                     only after "Download VISE"
cache\github\                    cached GitHub answers
logs\                            app.log, api.log (5 files of 2 MB each, rotated)
WebView2\                        the window's browser data
LIVE-RUN.lock, LIVE-RUN.stop     while a run is live, and while a stop is asked
```

A run folder holds `run.json` (what was run, with every condition), `report.md`, `results.json` (the figures),
`checks.json`, `harness.log` (rbench's own lines with seconds since the start), `runner.log`,
`presentmon-frames.csv`, `scenario.jsonl` (the plugin's events), the camera files of each pass, the hook's log in
`shvi\`, and `data\`: the game's data folder of that run (made from your snapshots).

## The game must be on a screen

PresentMon records the frames that are presented; when no frame is shown on any screen it records nothing. This
happens on a laptop whose lid is closed with no other screen active, and when Windows has switched the display off.
A closed laptop also cools differently from an open one, which changes how long the graphics card and the processor
hold their clocks. So, for every run:

- keep the laptop's lid open (or a screen connected and active) and the display on, and do not close the lid during
  a run; setting the lid action to "do nothing" is not enough;
- keep the lid the same for every run you want to compare.

rbench reads the lid, the console display and the active screens before a run and at its end. A run is refused (the
preflight fails) when the lid is closed and no other screen is active, or when the display is off; it warns when the
lid is closed with an external screen active, when the screens cannot be read with the lid closed, or when the display
is dimmed. A desktop PC has no lid and is judged by its display alone. Every run records the state at its start and
end; a run whose frames could not be seen is invalid (check `run.display`), a run whose lid was opened or closed
during the run gets a warning, and the lid is a blocking condition in comparisons.

## The launcher runner

The launcher runner is an optional runner that comes with its own launcher and its own built-in benchmark of the
same route. rbench names no such product; it shows the product's own name when it finds it. When it is installed (rbench looks in its usual install folder, or in the folder set in
Settings), rbench lists it as a runner with its version. It only reads the launcher runner's files until you open its card or
start a launcher-runner run. rbench drives one series of the launcher runner's command line; another version is shown as "unsupported
version" and its runs are refused instead of failing halfway.

- The launcher runner flies the route with its own built-in benchmark, hook, plugin and save. rbench captures its engine with
  PresentMon like any runner, copies the launcher runner's run folder into its own and imports the launcher runner's figures beside its own.
- In the launcher runner's own settings, switch on "Pure measure (no performance panel)"; otherwise the launcher runner draws its panel over
  the measured pictures and its runs are not ranked against the others.
- **On equal terms.** A launcher-runner run under preset a differs from the other runners in blocking conditions (the
  title's temporal anti-aliasing field, the save). With "Compare with the launcher runner on equal terms", every runner of the
  job uses preset `a-taa1` and the launcher runner's bundled save (copied into rbench's snapshots), so that the runs can be
  ranked; the comparison then names the caveat "the launcher runner uses its own hook, plugin and warm-up".
- **Stop.** rbench sends the launcher runner's stop command, waits a few seconds, then closes the launcher runner's game window, which ends
  the benchmark; only if the engine is still there 20 seconds later does rbench end the engine that run started.
  the launcher runner's launcher is never ended, because it restores the game's files it changed for its benchmark.

## Troubleshooting

**"The data folder cannot be used" / a run is refused with a work-folder check.** The message names the folder and the
rule (not plain ASCII, a space, too long). Choose a folder such as `C:\rbench-data` (Setup, step 1), or move the
runs or the library in Settings, Folders.

**The capture test fails, or "the capture needs an elevated console or the installed rbench".** Answer Yes to the
administrator prompt ("Test capture" again). In Settings, Frame capture, "Clean up" ends a capture session an earlier
run or a crash left behind. From a source checkout or a console you started yourself, the capture helper refuses to
work for anything but the installed launchers: start that console as administrator (backend Direct). If the capture
works with "Run as administrator" but not with the helper on your PC, choose backend Direct and start rbench as
administrator, and please report it.

**The hook or the plugin did not load.** In Settings, "Verify hook pack": it names any file that differs. Check that
the runner build passed detection (Runners). An antivirus program may have removed or blocked `shvi_core.dll`, the
plugin or rbench's `xinput1_4.dll`: restore them, or reinstall rbench. The run's `harness.log` and `shvi\shvi.log`
say how far the hook came.

**The flight check or a run never reaches the world, or the camera is off the route.** The save is probably not in
free roam: load it in the game yourself. A save that starts in a mission, a cut-scene or inside a building moves the
character or blocks the flight; make a new manual save in free roam (Setup, step 7, "Play once to make a save").

**The game shows its terms or brightness screen during a run.** The title profile is missing or from another game
version: take a new one in Setup, step 6.

**A run is invalid.** Its page lists the failed checks in plain words. The most common: `clean.pipelines` (the runner
made pipelines during the measured flight: use the warm lap), `camera.*` (a hitch or a moved character: see the save
above), `run.display` (see [The game must be on a screen](#the-game-must-be-on-a-screen)), `run.power` (the PC ran
on battery).

**No frames were recorded.** See [The game must be on a screen](#the-game-must-be-on-a-screen).

**"rbench shows its window with the Microsoft Edge WebView2 Runtime, which this PC does not have".** Yes opens
Microsoft's WebView2 page (its Evergreen Standalone Installer works offline); No opens rbench in your web browser
(`rbench.exe --browser`; keep the small rbench window open while you use it).

**A download fails.** The message says why: no connection, a host outside the allowed list, a size or hash mismatch
(the file is deleted), or GitHub's limit of 60 requests an hour without an account (the message says when it resets).

**A source build fails.** See the plain-words reason and the log in the runner's `logs\` folder; nothing was added.

**rbench was ended during a run** (Task Manager, a crash). The runner ends with it (job object) and the capture helper
stops its capture when it sees rbench gone. The next run marks the unfinished run aborted and removes its stale lock;
from a console, `rbench-cli stop` does the same at once and ends what is left of rbench's own processes.

**SmartScreen or an antivirus program warns.** Compare the installer's SHA-256 with `SHA256SUMS.txt` on the release
page. rbench embeds Python, ships a controller proxy DLL and a hook DLL that loads into the runner's process; such
patterns trigger heuristics. Report a false positive to your antivirus vendor.

## Command line

`rbench-cli.exe` (install folder) and `python -I bench.py` (a source checkout) take the same commands:

```
rbench-cli [--config FILE] [--fake] <command> ...
```

| Command | What it does |
| --- | --- |
| `doctor` | the state of everything a run needs; changes nothing |
| `setup [--force]` | verify the hook pack and runtimes, build the proxy (source checkout), prepare the hosts of the runners |
| `runners` | the runners a run may name, with profile and default build |
| `timed [<program>] [--scene TEXT] [--seconds 60] [--countdown 10] [--label TEXT] [--lab dlss\|fsr\|xess\|game]` | a timed run of a game that is already running (`timed` alone lists the programs with a window) |
| `run <runner> [options]` | one benchmark run |
| `job <file> [--plan]` | several runs as one job; `--plan` prints the order, the preflight and the estimate only |
| `play <runner> [--build KEY] [--purpose profile\|save] [--data-dir FOLDER]` | Play once; `--data-dir` continues in the folder of an earlier one |
| `summarize <run folder or run id>` | analyse, check and report a run again |
| `compare [<run folder> ...] [--latest] [--preset a] [--out FILE]` | a comparison in Markdown; `--latest` takes the newest complete run of each runner for the preset |
| `list` | the runs, newest first, with status, mean of zones and verdict |
| `stop` | from a second console: ask the live run to stop, wait for it, then end what is left of rbench's own processes |

Options of `run`:

| Option | Meaning |
| --- | --- |
| `--build KEY` | the build (default: the runner's default build) |
| `--preset NAME` | `a` (default), `a-taa1`, `b` |
| `--zones 1,2` or `--zones all` | the zones to fly (default: all) |
| `--warm` | fly the zones twice and measure the second lap |
| `--provider shvi` or `--provider vise` | the flight hook (default: `shvi`, the hook pack) |
| `--input keys` or `--input script` | how buttons are pressed (default: `keys` for `shvi`, `script` for `vise`) |
| `--label TEXT` | free text stored with the run |
| `--dry-run` | prepare the run folder and print the command line and environment; start nothing |

Exit codes of `run`: 0 complete, 1 failed, 2 wrong arguments, 3 incomplete (some passes finished), 4 refused before
anything was started, 5 aborted (stopped, or the game or another runner was started).

A job file (`rbench-job-1`); keys left out take the defaults of your settings:

```json
{"schema": "rbench-job-1",
 "runs": [{"runner": "my-runner", "build": null}, {"runner": "other-runner", "build": null}],
 "preset": "a", "zones": "all", "repeats": 3, "warm": true, "order": "interleaved",
 "provider": "shvi", "input": "keys", "label": "after driver update", "kelvaroq_parity": false}
```

The console shows one line per stage with the seconds since the start; the same lines go to the run's `harness.log`.
Ctrl+C stops a run in order (a second Ctrl+C cuts the waits short). The installed `rbench-cli` uses the capture
helper like the window; from a source checkout the capture needs a console started as administrator.

**Fake mode.** `--fake` runs everything with a stand-in runner and synthetic frames: no game, no runner, nothing
elevated. A fake run is quick and measures nothing; its checks warn that the frames are synthetic.
`python -I tools/dev_server.py --fake --demo --open` serves the window's page to your browser in fake mode, with
constructed demo runs, over a temporary data folder.

## Portable data folder and environment variables

| Variable | Effect |
| --- | --- |
| `RBENCH_DATA_ROOT` | the data folder instead of `%LOCALAPPDATA%\rbench` (a portable or test setup), for example `D:\data\rbench`; the path rules apply |
| `RBENCH_CONFIG` | a settings file for `rbench-cli` instead of the data folder's `settings.json` (as `--config`) |
| `RBENCH_HOOK_PACK` | another hook pack folder (a source checkout uses `hookpack\` beside the package) |
| `RBENCH_REAL_DATA` | for developers: folders with real data that opt-in tests may read (see CONTRIBUTING.md) |
