<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
# rbench

**Runner benchmark: measure and compare runner builds on your PC.** rbench flies the same scripted camera route
through the same title in several runners (and in several builds of one runner), records every frame with Intel
PresentMon, checks that each run was made under the conditions it claims, and tells you which build is faster and
whether the difference is larger than the noise.

- **Status:** version 0.5.0. Tested with NVIDIA graphics cards; on AMD and Intel cards
  rbench uses preset b and marks the results "graphics vendor not verified". Windows 10 and 11, x64 only.
- **rbench ships no game files and downloads none.** You need your own copy of the game and the runners you want to
  compare, and rbench recommends none: you add the ones you trust. (The Lab testing tab shows the public list of a
  community tracker as it stands.) Building a runner from source runs that project's own build scripts on your PC, so
  build only projects you trust.
- rbench is not affiliated with the game's publisher or with the authors of any runner.

![The Compare screen with real results: Suspect v1.2.0 and Vodka v0.8.1, three runs each, 0.7 % apart, no lead called](docs/images/compare-example.png)

*The Compare screen with real results. [What they mean](#a-real-example).*

Contents: [A real example](#a-real-example) · [Before you start](#before-you-start) · [Install](#install) ·
[First start](#first-start-the-setup-wizard) · [Add runners](#add-runners) · [Run a benchmark](#run-a-benchmark) ·
[Results and comparisons](#read-results-and-compare) · [What rbench does to your PC](#what-rbench-does-to-your-pc) ·
[Troubleshooting](#troubleshooting) · [Command line](#command-line) ·
[Build from source](#build-rbench-from-source) · [Licence](#licence-and-third-party-notices)

The [user guide](docs/user-guide.md) describes every screen and setting; [how rbench measures](docs/method.md)
describes the flight, the figures and the checks.

## A real example

Is Suspect v1.2.0 faster than Vodka v0.8.1? Each was flown three times through all six zones, taking turns, with the
warm lap on. It took about two hours on one laptop with an NVIDIA graphics card, with preset a (4K output, DLSS
Quality, no frame generation).

**On this PC, neither is faster.** Suspect came out 0.7 % ahead, and rbench calls a lead only from 3 %.

| | Suspect v1.2.0 | Vodka v0.8.1 |
| --- | --- | --- |
| **Mean of zones** | **32.31 fps** | **32.08 fps** |
| Median frame time | 31.00 ms | 31.28 ms |
| 1 % low | 20.7 fps | 21.0 fps |
| Difference between its own three runs | 0.7 % | 1.4 % |
| Zone 1, island-road | 34.88 fps | 34.33 fps |
| Zone 2, downtown | 32.67 fps | 32.64 fps |
| Zone 3, coast | 31.25 fps | 30.73 fps |
| Zone 4, port-road | 32.57 fps | 32.08 fps |
| Zone 5, house | 31.99 fps | 31.54 fps |
| Zone 6, fast-drive | 30.67 fps | 30.88 fps |

Each figure is the median of three runs. All six runs were "valid with warnings". Two of the warnings matter here:

- Suspect showed its frames without NVIDIA's Streamline layer, and Vodka used it. rbench advises comparing only runs
  made the same way and lists the difference with the comparison, so this compares the two runners as they start,
  not under identical conditions.
- In Vodka's third run, the way its frames reached the screen changed for part of zone 4, as when another window comes
  over the game. That run was Vodka's slowest (31.63 fps; the other two were 32.08 and 32.09).

These are results from one PC and these two versions. Yours may differ, which is what rbench is for.

## Before you start

You need:

1. **Windows 10 or 11, x64.** Administrator rights once to install, and once per app session for the frame capture
   (one prompt: PresentMon's event trace needs it).
2. **Your own copy of the game's executable.** rbench reads it to check that it is the build its route was made for
   (image time stamp and size) and never changes it.
3. **A manual save made in free roam**, outside a mission, in any runner's data folder. No such save yet? The setup
   wizard's "Play once" starts a runner for you (no benchmark): play until free roam, save manually in the pause
   menu, quit, and rbench takes a copy of that save. Or use the ready-made save the same step offers (one small
   download), or import a save you have from somewhere else from its folder.
4. **A graphics card that runs the runners.** rbench is tested on NVIDIA cards (default preset a: 4K output, DLSS
   Quality). On AMD and Intel cards rbench uses preset b (the title's own upscaler) and marks every result "graphics
   vendor not verified".
5. **Runners**: the programs that run the title and that you want to compare, as an `.exe` you already have, or as
   a public repository (its newest release, or built from source), on GitHub or on a public site that runs Forgejo or
   Gitea, such as codefloe.com.
6. **Only to build a runner from source:** git, rustup with cargo, the Visual Studio 2022 Build Tools (C++ x64) and
   the Windows SDK, installed by you. rbench names what is missing and never installs a toolchain itself.

How long things take:

| What | Time |
| --- | --- |
| Install | about 1 minute |
| Setup wizard | 10 to 15 minutes, plus the time to reach free roam if you still need a save |
| One run of all six zones with the warm lap | about 19 minutes; the first start of a new build takes longer while the runner prepares its shaders |
| The default job: 3 runners x 3 repeats | about 3 hours |

## Install

1. Download `rbench-<version>-setup.exe` and `SHA256SUMS.txt` from the project's [Releases page](../../releases).
2. Check the file before you start it. In PowerShell:

   ```
   Get-FileHash .\rbench-0.5.0-setup.exe -Algorithm SHA256
   ```

   The hash must equal the setup's line in `SHA256SUMS.txt` (upper or lower case does not matter).
3. Start the setup. While rbench's releases are not code-signed, Windows SmartScreen may say "Windows protected your
   PC": choose "More info", then "Run anyway". The administrator prompt then names an unknown publisher.
4. The setup asks for administrator rights once and installs for all users into `C:\Program Files\rbench`, with a
   Start menu entry "rbench" (a desktop shortcut only if you tick it). It does not ask for another folder: rbench's
   capture helper runs with administrator rights from there, so only administrators may change that folder (a silent
   setup's `/DIR=` must name a folder inside Program Files).
5. rbench's window needs the **Microsoft Edge WebView2 Runtime**, which Windows 11 and most Windows 10 PCs already
   have. If it is missing, the setup runs Microsoft's WebView2 installer, which downloads the runtime from Microsoft.
   **Offline, or blocked by a proxy or a policy?** The setup still finishes and says so. Install the runtime later
   from Microsoft's WebView2 page (its "Evergreen Standalone Installer" works offline), or start
   `rbench.exe --browser` to use rbench in your web browser instead.

The release page also holds `rbench-<version>-source.zip` and the hook pack's source zip: the complete corresponding
source of what the setup installs.

Uninstall from Windows Settings, Apps. The uninstaller removes the program and its capture folders and asks whether
to keep your data in `%LOCALAPPDATA%\rbench` (results, runner builds, saves, settings, and the launchers rbench took
from releases, with the game files they put beside them); the default is to keep it. It never deletes a data folder you
chose yourself.

## First start: the setup wizard

rbench opens a setup wizard on its first start. Every step can be revisited later in the Setup tab.

1. **Welcome and data folder.** What rbench does, the prerequisites above, where your data is kept and what rbench
   uses the network for. Then the data folder check. The runners, the flight plugin and PresentMon work only with
   plain, short paths, so every folder rbench runs in must be **plain ASCII, without spaces, and short** (a run
   folder at most 120 characters). The default data folder is `%LOCALAPPDATA%\rbench`, under your user profile; if
   your account name has a space or a letter such as ö, that path breaks the rule. Step 1 then says so and offers a
   folder that works with one press ("Use C:\rbench-data"); "Choose another folder" takes any other. The runs, the
   runner library, the snapshots and the main saves lie there from then on, except what already lies in another
   folder that works. Settings and logs stay in `%LOCALAPPDATA%\rbench`.
2. **Game file.** Pick the game's executable. rbench checks that it is a 64-bit program with the expected image time
   stamp and size, and keeps its path in your settings only.
3. **Runtimes.** The runners need runtime libraries in the exact versions they were built for. rbench shows your
   graphics card and offers the Direct3D 12 Agility runtime (from Microsoft's NuGet), and on NVIDIA cards also DLSS
   and Streamline (from NVIDIA's GitHub repositories). Each item shows its source, its licence and its size; nothing
   is downloaded until you choose Download. Every file is checked against a pinned SHA-256 and its signer. A runner
   that was made for another Direct3D 12 runtime gets that one, in the same way, when you add it.
4. **Frame capture.** "Test capture" starts rbench's capture helper (one administrator prompt), which checks the
   bundled PresentMon (version, hash, Intel's signature) and stops again.
5. **First runner.** Add at least one runner (see [Add runners](#add-runners)).
6. **Title profile.** The game asks for its terms and brightness on its first start. rbench needs a settings profile
   in which you answered them yourself: pick one that rbench found, or "Play once" starts a runner in a fresh folder,
   you answer those screens and quit, and rbench takes a copy. On an NVIDIA card the step offers the runner's NVIDIA
   profile before that ([Add runners](#add-runners)).
7. **Benchmark save.** Pick a manual save made in free roam (autosaves are marked as a poor choice). No usable save?
   "Play once to make a save": play until free roam, save manually, quit, then pick the new slot. Or use the
   ready-made save, or import one from a folder.
8. **Flight check.** One short flight of zone 1 (about 3 minutes; the first flight of a new runner can take 20 minutes
   or more) checks the hook, the plugin, the save and the capture. A failure names the step that failed. You may skip
   it.
9. **Done.** Add more runners, or run a benchmark.

## Add runners

Runners tab, "Add runner". A runner keeps several builds side by side; every result names the exact build.

- **Pick program.** Choose a runner `.exe` you already have. rbench inspects it without starting it (a 64-bit
  runner program of a family rbench can fly), finds its shader folder if it has one, and copies the program and its
  files into its library. Your original folder is only read.
- **Download release.** Paste a repository address such as `https://github.com/<owner>/<repo>` (or `owner/repo`).
  rbench lists the releases (stable ones; pre-releases on request) with the Windows `.zip` it would use; nothing is
  downloaded before you press "Download and add". It downloads only from GitHub's own hosts, checks the size and the
  SHA-256 that GitHub and the release publish, unpacks safely and keeps only the runner's files. Installers are never
  run. "Open launcher" on the card starts the runner's own launcher, in a folder of its own. rbench looks for newer
  releases when it starts and when you press "Check for updates"; "Update" adds one as a new build and keeps the old
  one.
- **From another site.** The address may also be on a public site that runs Forgejo or Gitea, such as
  `https://codefloe.com/<owner>/<repo>`. rbench does not check who is behind such a site: add only what you trust.
  Before the download it names the hosts that the file comes from and what it can check: the size, and the SHA-256 when
  the release has a checksum file. "Download and add" allows the download from these hosts and from no other. An update
  from the same hosts asks nothing new; when another host has the file, rbench asks first. When a release has no files
  and its text links to them on another site, rbench names that site and looks there only when you press the button.
- **Find on a site.** Search such a site for projects: `git.gtahub.st`, `codefloe.com`, a site that one of your runners
  comes from, or another one that you name. Type words or leave them out, and press "Search"; before that rbench asks
  the site nothing. You see each project's name, what it says of itself, its stars, its last change and how many
  releases it has. Projects without releases are left out until you switch "Only projects with releases" off. "Look"
  opens a project's releases under Download release. Most projects on such a site are no runners, and rbench checks none
  of them: add only what you trust.
- **Build from source.** Paste a repository address of either kind and choose a tag, branch or commit (the newest
  release tag by default). rbench checks your tools first (git, rustup and cargo, the Visual Studio 2022 Build Tools,
  the Windows SDK's `dxc.exe`, 5 GB of free disk) and shows the exact commands before anything runs: `git clone`,
  `rustup toolchain install` (only when the project's toolchain is missing), `cargo fetch --locked` and
  `cargo build --release --locked --offline`. The build runs with your normal rights; Cancel stops the whole build,
  and nothing enters the library unless the build succeeded and passed the checks. A build never runs during a
  benchmark.

rbench recognises a runner from the program itself (its environment-variable prefix and build id), never from its
name, and flies every runner of the family with one profile: the prefix the program uses, the log lines the family
shares, and the settings the program itself knows. A program it cannot fly is refused, and rbench says in plain words
why and what you can do instead.

On NVIDIA cards some runners want more of the driver's memory for shaders than NVIDIA gives a program by itself, and
with standard rights they cannot set that. "Apply NVIDIA profile" lets the runner's own program set it, with one
administrator prompt. rbench offers it before the first start: when you have added such a runner, in setup step 6 and
in the preflight of a run. You can go on without it; results show whether it was set.

### Play your own game

**Play** on a runner's card starts it with your own game, not with a benchmark. Your runners share one main save: the
menu goes on with it, or takes another save you have, a new game or a backup, and you can go on where you were in any
runner. Each runner keeps its own graphics settings, or a separate save if you want one. rbench backs the save up
before each session, and benchmarks never use it
([Play and your saves](docs/user-guide.md#play-and-your-saves)).

**Open launcher** starts the runner's own launcher, when its project has one or you have it already. A game you start
there plays on the launcher's own save. Pick that save in the menu of Play, and rbench copies it into your main save
([Builds and actions](docs/user-guide.md#builds-and-actions)).

<img src="docs/images/play-menu.png" width="520" alt="The menu that Play opens for a runner called alder: Continue my
main save is picked, with the save's title, its date and the runner that played it last; below it are Play another save,
Start a new game, Keep a separate save for alder, and Go back to a backup">

*The menu that "Play" opens. A demo with made-up runners and a made-up save.*

### Find runners to test: the Lab testing tab

The [PortWatch Lab](https://portwatch-vi.xyz/lab/) is a community tracker that collects players' test reports. The
Lab testing tab shows the runners it is testing now, with the Lab's own figures: how far testers get, frame rate,
number of testers, and how many more are wanted. From there:

- **Get it** opens "Add runner" with the repository filled in. A site other than GitHub is asked only when you press
  "Look up" there. When the list names no repository for a project, you download it yourself and pick its program.
- **Test it** leads through a report: start the game (Play does it), record two minutes to the Lab's standard, then
  open the numbers and the Lab's form. It also works with your own copy of a runner that rbench cannot add.

Anyone can put a runner on that list, and rbench checks none of them: get only what you trust. rbench reads the list
from the Lab's site when you open the tab and sends nothing; you file the report yourself.

## Run a benchmark

Run tab. Choose:

- **Runners and builds** (tick boxes).
- **Preset**: `a` = 4K output, DLSS Quality (render 2560x1440), frame generation off (the default on NVIDIA cards);
  `b` = 4K output, the title's own upscaler (the default on other cards). Both pin six of the title's own settings to
  the same values in every runner. `a-taa1` is preset a with the title's temporal anti-aliasing field at 1 in every
  runner (for comparisons with runners that fix that field themselves). "My settings from" a runner gives every
  runner of the job the graphics settings you play with in that one; such runs are ranked only with their like.
- **Zones**: all six by default (449 seconds of measured flight).
- **Weather**: sunny by default, or overcast, fog or rain for the whole flight. Runs are ranked only with runs in the
  same weather.
- **Repeats**: 3 by default. Repeats of one build are combined; they are how rbench knows the noise.
- **Warm lap**: on by default. The route is flown once unmeasured first, so that the measured lap does not include
  the runner preparing its shaders (runs without it often fail the check for pipelines made during the flight).
- **Screenshots**: off by default. Three pictures of every zone, taken in the warm lap, so that Compare can lay two
  runners' pictures of the same place on top of each other.
- **Order**: interleaved (each runner once, then again, so that slow drift such as heat hits all of them alike) or
  grouped.

The plan shows the run order, a time estimate and a preflight list before you press Start, and it names what the ticked
runners will not have in common (a setting, NVIDIA's Streamline layer, the weather). One job runs at a time.

During a run the game runs full-screen: keep your hands off the mouse and keyboard, and keep the game on a screen (on
a laptop: lid open, or another screen connected, and the display on). rbench brings the runner's window to the
front, presses the buttons the game needs through its own virtual controller in that runner only, and flies the
camera along the route. The Run tab shows the stages, the zone timer and the runner's warnings. While a run flies,
the **Advanced** tab shows what the game itself reports about every 5 seconds: its frame rate, its frame times,
shaders being built and hitches. rbench's own measured figures come when the run ends.

**Stop** closes the runner's window, stops the capture and marks the run aborted; the remaining runs of the job are
skipped. "Force stop" can be used 60 seconds later and ends the runner at once.

### A runner rbench cannot fly: the timed run

The card "Timed run" on the Run tab records a game that is already running: start the game yourself, pick its
program, name the scene you are going to play and press Start. After a countdown rbench records 60 seconds while
you play, with the same capture and the same figures. It needs no hook pack, save or route, so it works with every
runner. The scene is played by hand and the game's settings are yours, so compare timed runs only with timed runs
of the same scene; rbench never ranks them against a flight. Of a game that rbench's Play started, rbench also reads in
the game's log whether frame generation was on; such a run is not ranked with one without.

A timed run can also be made to the testing standard of the PortWatch Lab, a community tracker of test reports:
its page then shows the numbers the Lab's form asks for and saves the frame-time log the form accepts. rbench
sends nothing; you file the report yourself.

## Read results and compare

Every run gets a **verdict**:

- **valid**: every check passed and the frame capture is healthy;
- **valid with warnings**: the figures stand, with something you should know (listed);
- **invalid**: a check failed, the capture is not healthy, or no zone has figures. The figures are shown but never
  ranked; the failed checks say why, in plain words.

The figures, per zone and for the run: the **mean of zones** (the average of the zones' frame rates, each zone the
same weight: the headline figure), the frame rate over all frames, 1 % and 0.1 % lows, the median frame time and the
95th, 99th and 99.9th percentiles, frames over 100 ms, and the worst frame. A run also shows the most video memory and
RAM the game used in the measured lap, and warns when the graphics card was nearly full. Each zone has a frame-time
chart and a histogram. [How rbench measures](docs/method.md) defines each figure.

The **Compare** tab ranks runner builds:

- Runs of the same build are **repeats**. A build's figure is the **median of its valid repeats**; repeats are never
  ranked against each other. Two builds of one runner are ranked against each other: that is how builds are
  compared.
- The **repeat spread** of a build is (largest - smallest) / median of its valid repeats' mean of zones.
- A **lead** is called only when the leader's mean of zones is at least 3 % above the runner-up's **and** the
  runner-up's median frame time is at least 3 % longer. When a build's repeats spread more than 3 %, that spread is
  the noise to clear instead. Identical runs differ by a few percent, and one long freeze moves the mean but not the
  median. Lows, high percentiles and stutter counts are shown but never decide.
- The **comparability banner** groups the conditions the runs were made under:
  - **blocking** differences stop a ranking (for example the route, the zones, the preset, the save, the graphics
    card and driver, the display mode, the power source, the laptop's lid): only the largest group of builds that
    agree is ranked, and the others are listed as "not ranked" with the fields that differ. When several groups are
    equally large, nothing is ranked. An old run that does not record a condition can be ranked, with a note, but it
    never brings together two builds that differ in it;
  - **caveats** are named beside the lead but do not stop it (for example the hook or plugin build, the warm-up, the
    runners' rights, rbench's version);
  - **information** is only shown (for example the runner build itself).
- **Invalid runs** are listed apart with their reason, unless you tick "Include invalid runs".

Exports (Markdown, CSV, JSON) and "Copy diagnostics" leave out folder paths, your user and machine name, the game
file's hash and the profile id.

### Look closer: the Advanced tab

The **Advanced** tab lists every run and every zone in one table with all their figures; you can sort it, filter it
and keep your filters under a name. Select a row to see that flight frame by frame: each candle is one second of a
zone (the whole run is drawn in longer stretches, and the chart says how long), and what the game's own log says
(shaders being built, hitches) is marked on the same time line. Up to four runs can be
laid over each other for one zone, to see in which seconds one is slower. "Map" is a coloured table with one row for
each run and one column for each zone. A change in percent is against a base you pick; this tab never ranks, Compare
does. While a run flies, its Live view shows what the game itself reports.

![The Advanced tab: one zone of a run of a runner called alder, drawn as one candle for each second, with one stutter at 30 seconds, and below it the table of all runs with their verdicts and frame rates](docs/images/advanced-example.png)

*The Advanced tab, with the frames of the run that is selected in the table. A demo with made-up runners and figures.*

## What rbench does to your PC

**Folders.**

| Folder | What is in it |
| --- | --- |
| `C:\Program Files\rbench` | the program: launchers, the Python runtime, the app, the hook pack, PresentMon 2.6.1, rbench's controller proxy, licences |
| `%ProgramData%\rbench\capture` and `logs` | the capture helper's working folder and log (owned by Administrators) |
| `%LOCALAPPDATA%\rbench` (when you chose a data folder, `runs\` and `library\` lie there instead, and `snapshots\` and `play\` when setup step 1 placed them there; Settings, Folders, shows where each is) | `settings.json`, `advanced-page.json` (your settings of the Advanced tab), `save-folders.json` (the folders where rbench found saves of the game), `runs\`, `jobs\`, the runner `library\` (builds, host folders, shader caches, downloads, runtimes), `snapshots\` (copies of your save and profile), `play\` (your main save, the runners' own saves and settings, the backups, and the launchers rbench took from releases), `vendor\` (VISE and VIrage's flight file, only when you downloaded them), `cache\advanced\` (what the Advanced tab worked out from your runs; safe to delete), `logs\`, the window's `WebView2\` data |

A runner's shader cache can grow to several GB; Settings shows the sizes, and "Clear cache" (Runners) moves a cache to
the Recycle Bin. Removing a build or a runner also uses the Recycle Bin.

rbench never writes into the game's folder, a runner's original folder, your own data folders and saves (it only
copies from them) or the folders of an installed runner, and it changes no Windows setting (power plan, display mode,
graphics driver settings) except the NVIDIA profile when you apply it. A launcher you open is the runner's own program:
what it changes on your PC, it changes without rbench too.

**Processes and rights.**

- `rbench.exe` runs with your normal rights. It holds the window, the engine and a small web server for its own page
  that listens on `127.0.0.1` only (a one-time secret and a session cookie; no other PC can reach it).
- **Runners** start with standard rights (also when rbench itself runs as administrator, unless you change that in
  Settings, Runs) inside a Windows job object, so they end when rbench ends. While a run is live, rbench keeps the
  PC awake, and it stops the run at once when another runner from your library is started. The one exception is "Apply
  NVIDIA profile": when you press it, the runner's own command for that runs once with administrator rights.
- **Frame capture:** `rbench-capture.exe` is the only part with administrator rights (one prompt per app session).
  It runs only the bundled, signature-checked PresentMon, which records the frames of processes with the runner's
  program name in an event-trace session named `rbench_pm_frames`; it takes no program, path or switch from the app.
  It exits after 30 minutes without work, and stops its capture in order when you log off or shut down.
- **Build tools** (git, rustup, cargo) run with your normal rights, only for "Build from source".
- **A launcher** starts through Windows, as with a double-click, only when you press "Open launcher". It and its games
  go on when rbench ends, and rbench never ends them.
- rbench ends only processes it started itself.

**Network.** rbench connects only for what you ask, plus the update checks:

| Host | What for | When |
| --- | --- | --- |
| GitHub: `api.github.com`, `github.com`, `codeload.github.com`, `release-assets.githubusercontent.com`, `objects.githubusercontent.com`, `raw.githubusercontent.com` | runner releases and their updates; a launcher that is a file of its own; rbench's own update check (`releases/latest` and `rbench-latest.json`); the optional downloads of the ready-made save, VISE and VIrage's flight file | when you add or update a runner; when you press "Open launcher" and the stored release holds none (the list of releases), and after your yes (the file); when you use the ready-made save, download VISE, or run `rbench-cli virage install`; update checks when you press "Check for updates" (Runners) or "Check now" (Settings), and when rbench starts, at most every 6 hours for runners and once a day for rbench (Settings, Updates switches these off); none during a run |
| The sites you search or add runners from, such as `codefloe.com`, and the hosts that keep their files; rbench names each one before a download | a site's list of projects; releases, source files and updates of these runners; a launcher that is a file of its own | when you press Search for a site, or look up, add or update such a runner; when you press "Open launcher", as for GitHub; update checks at the same times as for GitHub; no search and no update check during a run |
| The PortWatch Lab: `portwatch-vi.xyz` | its public list of builds (one file, `data/community.json`) | when you open the Lab testing tab or press Refresh there; kept for 15 minutes, never read during a run |
| Microsoft NuGet: `api.nuget.org` | the Direct3D 12 Agility runtime | setup step 3, after your yes; another version of it when you add or update a runner that needs it, once, after your yes |
| NVIDIA's GitHub repositories: `github.com/NVIDIA/DLSS` (served by `raw.githubusercontent.com`), `github.com/NVIDIA-RTX/Streamline` | DLSS and Streamline, NVIDIA cards only | setup step 3, after your yes |
| Microsoft | the WebView2 Runtime, by Microsoft's installer | at install, only if the runtime is missing |
| GitHub or the runner's own site, `static.rust-lang.org`, `crates.io` | git, rustup and cargo of a source build (your own tools) | "Build from source", after your yes |

**No telemetry.** rbench sends no usage data, results or crash reports anywhere.

## Troubleshooting

The [user guide](docs/user-guide.md#troubleshooting) has more. The usual cases:

- **"The data folder cannot be used"**: its path has a space or a letter such as ö, or is too long. Press
  "Use C:\rbench-data" in Setup, step 1; what you have already is taken along.
- **The capture test fails, or a run says the capture is not ready**: the administrator prompt was declined (choose
  "Test capture" again and answer Yes), or a capture of an earlier session is left over (Settings, Frame capture,
  "Clean up"). From a source checkout the capture needs a console started as administrator.
- **The hook or the plugin did not load** (flight check or run): press "Verify" beside "Hook pack" in Settings, and
  check that the runner build passed detection. An antivirus program may have removed or blocked a file of the hook
  pack or of rbench's proxy: restore it, or reinstall rbench.
- **The save does not start in free roam** (the flight check fails before zone 1, or the camera is not on the
  route): load the save in the game yourself. If it starts in a mission or a cut-scene, make a new manual save in free
  roam (Setup, step 7, "Play once to make a save").
- **No frames recorded**: the game must be shown on a screen during the whole run. With a laptop's lid closed and no
  other screen, or with the display switched off, nothing is shown and PresentMon records nothing; such runs are
  refused, or invalid.
- **"rbench shows its window with the Microsoft Edge WebView2 Runtime, which this PC does not have"**: install the
  runtime from Microsoft's WebView2 page, or choose No to use rbench in your web browser (`rbench.exe --browser`).
- **A source build fails**: the message names the cause in plain words (linker or Windows SDK missing, a locked
  dependency refused, a compile error at that commit, disk full, an antivirus program); the build log is kept in the
  runner's `logs\` folder. Nothing enters the library.
- **SmartScreen or an antivirus program warns**: compare the setup's SHA-256 with `SHA256SUMS.txt`. rbench embeds
  Python, ships a controller proxy DLL and a hook DLL that loads into the runner, which heuristics may dislike.

## Command line

`rbench-cli.exe` in the install folder runs the same engine without the window. Windows does not find it by its name
alone. Open PowerShell and type this line first, in every new PowerShell window; then the commands work as written:

```
Set-Alias rbench-cli "C:\Program Files\rbench\rbench-cli.exe"
```

| Command | What it does |
| --- | --- |
| `rbench-cli doctor` | the state of everything a run needs; changes nothing |
| `rbench-cli runners` | the runners a run may name, with profile and default build |
| `rbench-cli run <runner> [--build KEY] [--preset a] [--zones 1,2] [--warm] [--label TEXT] [--dry-run]` | one benchmark run |
| `rbench-cli job <file> [--plan]` | several runs as one job, from a job request file |
| `rbench-cli play <runner> [--purpose profile]` | Play once (`--purpose save` to make a save) |
| `rbench-cli timed [<program>] --scene TEXT [--seconds 60]` | a timed run of a game that is already running |
| `rbench-cli list`, `summarize <run>`, `compare [<run> ...] [--latest]` | the runs; a run's report again; a comparison |
| `rbench-cli stop` | from a second console: stop the live run and clean up |
| `rbench-cli virage install` | download VIrage's flight file, for a flight without a save (see below) |
| `rbench-cli --fake <command>` | the same with a stand-in runner and synthetic frames: no game, nothing elevated |

The installed `rbench-cli` uses the capture helper like the app. Every command and option is in the
[user guide](docs/user-guide.md#command-line).

**New: flying without a save, a first version.** A flight normally starts from your benchmark save. The command line,
and only the command line, now has a first version of a second way. `rbench-cli virage install` downloads VIrage's
flight file (a file of the VIrage project, GPL-3.0-or-later; it is no part of rbench).
`rbench-cli run <runner> --provider virage` then starts a new game with it and flies the same route, with no save.
Results made this way are ranked apart: never with runs from a save. The flight file and rbench's proxy have flown
this way in one trial, started by hand, on one PC that has no antivirus program. The command itself has not flown a
game yet, and nothing more is proven, so the benchmark save stays the default and the recommended way for now. The
[user guide](docs/user-guide.md#flying-without-a-save) has the steps.

## Build rbench from source

The engine is Python with the standard library only; the window is plain HTML, CSS and JavaScript without a build
step. Clone with long paths switched on (`git clone -c core.longpaths=true <address>`): a few test fixtures have
names longer than Windows allows by default. In such a clone, with Python 3.12 or later:

| Command | What it does |
| --- | --- |
| `python -I tools/run_tests.py` | every test file on its own, then the totals |
| `python -I tools/dev_server.py --fake --demo --open` | the UI in your browser, in fake mode, with constructed demo runs |
| `python -I bench.py --fake setup`, then `python -I bench.py --fake runners` and `python -I bench.py --fake run <runner> --zones 1` with one of the names it lists | a fake run from the checkout: a stand-in runner and synthetic frames, nothing elevated (set `RBENCH_DATA_ROOT` to a test folder first to keep your own data folder out of it) |

A timed run of a game that is already running needs the least from a checkout: PresentMon 2.6.1
(`PresentMon-2.6.1-x64.exe`, from its project's releases) in `tools\presentmon\` of the data folder
(`%LOCALAPPDATA%\rbench`), and a console started as administrator: `python -I bench.py timed` lists the programs,
`python -I bench.py timed <program> --scene "..."` records one.

`python -I bench.py inspect <runner>.exe` says whether rbench can fly a runner's program on the route (it reads the
file and starts nothing).

A real run from a checkout needs a console started as administrator (the capture helper accepts only the installed
launchers), the hook pack unpacked into `hookpack\`, and rbench's controller proxy built with `proxy\build.cmd`
(Visual Studio 2022 Build Tools or newer). The launchers are built with `launcher\build.cmd`, the install image with
`tools\build_dist.py` and the installer with Inno Setup from `installer\rbench.iss`; `.github/workflows/release.yml`
is the exact recipe of a release. The hook pack (script-hook core, native table, flight plugin) is built in its own
repository, and its releases hold its complete source.

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md): GPL-3.0-or-later, a Developer Certificate of Origin sign-off, no game files and
nothing that describes your PC. Report security problems privately: [SECURITY.md](SECURITY.md).

## Licence and third-party notices

rbench is free software: you can redistribute it and/or modify it under the terms of the GNU General Public License
as published by the Free Software Foundation, either version 3 of the License, or (at your option) any later version
([LICENSE](LICENSE)). It comes with no warranty. Copyright (C) 2026 The rbench contributors.

[NOTICE.md](NOTICE.md) lists the third-party parts rbench includes, downloads on your request, or works with.
