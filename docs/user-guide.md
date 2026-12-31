<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
# rbench user guide

This guide goes through rbench's window screen by screen, then the data folder, the command line and the
troubleshooting cases. The [README](../README.md) is the short version; [how rbench measures](method.md) explains the
flight, the figures, the checks and the comparison rules.

Contents: [The window](#the-window) · [Setup](#setup) · [Runners](#runners) · [Lab testing](#lab-testing) ·
[Run](#run) · [Results](#results) · [Compare](#compare) · [Advanced](#advanced) · [Settings](#settings) ·
[About](#about) · [Your data](#your-data) · [The game must be on a screen](#the-game-must-be-on-a-screen) ·
[Troubleshooting](#troubleshooting) · [Command line](#command-line) ·
[Portable data folder](#portable-data-folder-and-environment-variables)

## The window

rbench's window has ten tabs: **Home**, **Setup**, **Runners**, **Lab testing**, **Run**, **Results**, **Compare**,
**Advanced**, **Settings** and **About**. The pill at the top right says what rbench is doing: "Ready",
"Running 4 of 9" during a job, or "Setup incomplete". Every status is shown with an icon and a word; every chart has
a table view; the tabs and all controls can be reached with the keyboard (Tab and the arrow keys).

**Home** shows what is ready for a benchmark (data folder, game file, graphics card, runtimes, hook pack, capture,
title profile, save), the latest comparison as bars, the most recent runs, and your runners with update badges.
"New benchmark" opens the Run tab.

A date or time in the window is your PC's own, written as `2026-12-29 14:05`. The names of run folders, the reports,
exports and logs, and the command line stay in UTC, which is the same everywhere, and so do the lines of a log that a
check quotes under "Details". Point at a time in a table to read it in UTC and find its folder. In the night the clocks
go back one hour comes twice, and two runs an hour apart can show the same time; their UTC times differ. The two
narrow lists of the Advanced tab leave out the year.

rbench looks for a new version of itself when it starts, at most once in 24 hours. When it finds one, a line above
every tab says so, now and at every later start, until you have installed it. "Check now" in [Settings](#settings)
looks at any time, except during a run. With the check switched off there, a start does not look and shows no line.

Long actions (downloads, builds, a data move, "Play once") run as tasks: a panel shows their progress, and Cancel
stops them. Only one benchmark job runs at a time, and no download or build runs during a benchmark.

Closing the window during a run asks "Stop the run and close?". When Windows logs off or shuts down during a run,
rbench stops the run in order (Windows shows "Stopping a benchmark run" for a moment) and marks it aborted.

## Setup

The setup wizard opens on the first start; afterwards the Setup tab shows the same nine steps with their state
(done, to do, optional). "Finish" works once the required steps are done; "Mark setup as not done" opens the
wizard again on the next start.

1. **Welcome and data folder.** The prerequisites, where your data is kept, what rbench uses the network for (no
   telemetry), and the data folder check. A folder rbench runs in must be plain ASCII, without spaces, and short: a
   run folder at most 120 characters, a runner's host folder at most 150. The flight plugin reads its paths with
   ANSI functions and the classic path length limit, and PresentMon and the runners are only known to work with such
   paths. If the default `%LOCALAPPDATA%\rbench` breaks the rule (an account name with a space or an accent), the step
   says so and offers a folder that works: press "Use C:\rbench-data", or "Choose another folder" for one of your own.
   rbench creates the folder with access for you, SYSTEM and Administrators only and keeps everything there that a
   runner is given: the runs, the runner library, the snapshots and the main saves. What the old folder holds already
   is copied and checked first; you can cancel the copy, and nothing has changed then. rbench deletes nothing of it:
   at the end it names the old folders, which you can delete yourself once everything is there. A folder that already
   works stays where it is. Settings, logs and caches stay in `%LOCALAPPDATA%\rbench`. Runs and "Play once" are
   refused until a folder passes.
2. **Game file.** Pick the game's executable. rbench checks that it is a 64-bit program
   and that its image time stamp and size are those of the build the route was made for, and says which check
   failed otherwise. The path stays in your `settings.json`; rbench never writes next to the game.
3. **Runtimes.** rbench reads your graphics card from Windows. On NVIDIA cards it offers the Direct3D 12 Agility
   runtime 1.620.2, DLSS 310.9.16 and Streamline 2.14.16; on AMD and Intel cards only the Direct3D 12 runtime, with
   the note that rbench is tested on NVIDIA and that preset b is the default. Each item names its source, its licence
   and its size. "Download" fetches them after your yes, checks each file's SHA-256 and signer, and stores them under
   `library\runtimes\`. The table shows each one as verified as soon as it is there. Cancel stops the download and
   leaves no partial file. This step also sets the default preset (a on NVIDIA, b otherwise). A runner that was made
   for another Direct3D 12 runtime gets that one when you add it ([Runners](#runners)).
4. **Frame capture.** "Test capture" starts the capture helper (one administrator prompt) and asks it for its state:
   PresentMon 2.6.1, hash checked, signature valid. If you decline the prompt, the step says so and offers the test
   again.
5. **First runner.** Opens the Add-runner dialog ([Runners](#runners)). The step is done when one runner has a valid
   build.
6. **Title profile.** The game shows its terms and a brightness screen on its first start. rbench needs a settings
   profile in which you answered them, so that its runs start without those screens. The step lists the profiles it
   finds (newest first), for example in the folders of earlier "Play once" starts. None? "Play once" starts the chosen
   runner build normally (no hook, no plugin, no capture) in a fresh folder; accept the terms, set the brightness,
   quit the game, and rbench takes a copy (a snapshot). Your own folders are only read. Some runners open a box of
   their own at their first start, for example about an NVIDIA setting: see [Troubleshooting](#troubleshooting). On an
   NVIDIA card the step offers "Apply NVIDIA profile" for the chosen build when its program has a command for it: press
   it before "Play once", so that the runner need not ask ([Builds and actions](#builds-and-actions)).
7. **Benchmark save.** The step lists the save slots it finds, in the folders of earlier "Play once" starts and in
   those of other launchers ([where rbench looks](#where-rbench-looks-for-saves)), with title, date, folder and
   version; autosaves are marked as a poor choice. Pick a **manual save made in free roam, outside a mission**: rbench
   snapshots the slot. A slot made with a runner of rbench is picked first, because the newest one of another launcher
   may stand in a mission. No usable slot? "Play once to make a save" starts the runner with your profile already in
   place: play until free roam (the opening of the game can take a while), save manually in the pause menu, quit, and
   pick the new slot. Not far into the game yet? "Use the ready-made save" downloads one small save that loads
   straight into the open world (from the project's page on GitHub, checked against the hash rbench was built with);
   everyone who uses it starts from the same place. Have a save from somewhere else (another PC, a backup, one a
   friend gave you)? "Import a save from a folder": pick the folder that holds its `7952987A` folder (a folder or two
   around it is fine), then one of its slots; rbench keeps its own copy. There is no Skip: every benchmark the window
   starts needs a save. (The command line has a first version of a flight without one: [Flying without a
   save](#flying-without-a-save).)
8. **Flight check.** One run of zone 1 (about 3 minutes) with the runner you choose: the hook loads, the plugin is
   ready, the game reaches the world, zone 1 is flown and the camera stays on the route. The first flight of a new
   runner can take 20 minutes or more, because its shaders are built first, and it may not count: then run the check
   again. A failure names the step, and "Open run" shows what went wrong. The step has its tick when the last check
   counts (valid, with or without warnings). "Skip (not checked)" is allowed. The check's run is kept with the label
   "setup check".
9. **Done.** A summary, "Add more runners" and "Run a benchmark".

## Runners

One card per runner: its name and colour, where its builds come from (release, source, picked program), its current
build and version, its profile, its cache size, an update badge, and its NVIDIA profile. There "set" and "not set when
last asked" are what the runner itself said last; "set by rbench" and "not set by rbench" are what "Apply NVIDIA
profile" did, because not every runner can tell (then the runner, or you, may have set it). "Set with" and a version
names another build of the runner whose program has the same file name: it shares the setting. The cache size is a dash
until rbench has counted the files, which it does not do while a benchmark, a timed run or Play runs.
"Builds" on the card lists its builds. Every result names the exact build it was made with.

### Add a runner

"Add runner" opens a dialog with four tabs. On an NVIDIA card its end offers "Apply NVIDIA profile" when the program
has a command for it: best pressed before the runner's first start ([Builds and actions](#builds-and-actions)).

**Pick program.** Choose the runner's `.exe`. If the game is running, **Use a game that is running** lists the
running programs that rbench can fly and fills the path in for you; after adding it, close the game, because rbench
starts it itself for each flight. rbench inspects the file without starting it: a 64-bit console program that exports
its Direct3D 12 version, imports the game-controller library rbench's proxy stands in for, and names its
environment-variable prefix. It looks for the runner's shader folder beside the program and two folders up, as the
runner itself does. Newer runners have none and are added without it; a program that needs the folder is refused
until you choose it. A program that asks for another version of Microsoft's Direct3D 12 runtime than rbench has or can
download (below) needs a `D3D12` folder of that version beside it; the runner's own launcher or installer puts it there.
rbench copies the program and the folders it needs into `library\runners\<id>\builds\exe-<hash>\`. **Version** names
the build in results; it is required when the program carries no build id. If the original program changes later, "Add
new build" on the card adds it as a new build.

**Download release.** Paste a repository address: `https://github.com/<owner>/<repo>`, with `.git`, `/releases` or
`/tree/<branch>` after it, or just `owner/repo`. "Look up" lists the releases (stable by default; "Include
pre-releases" for the others) with the Windows `.zip` rbench would use and which checksums exist. The line below the
list names the file, its size and the licence; nothing is downloaded before you press "Download and add". When a
release has several Windows builds, you pick one. rbench then downloads from GitHub's hosts only, checks the size and
SHA-256 against GitHub's record and against a `SHA256SUMS.txt` or `.sha256` file of the release when there is one,
unpacks with checks against unsafe paths, finds the runner program that passes the inspection (when there are several,
it asks you which one to add), and keeps the program, its shader and pipeline folders, its Direct3D 12 folder, its
DLLs and its licences. Installers and scripts are never started, and a launcher only when you press "Open launcher".
The build is named `rel-<tag>-<hash>`. Refused: a private or missing repository, a repository blocked by a takedown (the
reason and date are shown), a release with installers only, a checksum mismatch, a zip without a runner program.

Some releases hold only a launcher, which sets the runner up on your PC. rbench cannot add such a release: start the
launcher yourself, then add the program it made with "Pick program". While that game runs, "Use a game that is running"
lists it when rbench can fly it. An older release may still hold the program itself.

*From another site.* The address may also be on a public site that runs Forgejo or Gitea, for example
`https://codefloe.com/<owner>/<repo>`. rbench takes only an `https` address with a plain site name (no port, no user
name, no address in numbers, no name such as `localhost` or `nas.local`), asks the site by its public interface and
reads none of its web pages. When the site is of another kind, rbench says so; then download the zip yourself, unpack
it and use "Pick program". What is different from GitHub:

- **Which hosts.** rbench does not check who is behind such a site: add only what you trust. Such a site often keeps its
  files on another host. rbench asks the site for that host's name and shows it to you, before anything is downloaded.
  "Download and add" allows this download from the hosts named there and from no other. A later "Update" from the same
  hosts asks nothing new. When another host has the file by then, rbench names it and asks.
- **What is checked.** The size that the site names, and the SHA-256 when the release has a `SHA256SUMS.txt` or
  `.sha256` file; the file must be in it. Without one, only the size can be checked, and rbench says so before the
  download and at its end, also for an "Update". A file of more than 2.1 GB is not downloaded.
- **Files that are elsewhere.** Some projects publish a release without files, whose text links to them on another
  site. When the link leads to a repository of the same owner and name, rbench names that site and offers to look
  there; it does not go there by itself. Two sites are two sources: a runner from there gets a card of its own, with
  the site in its name when you have a runner of that name already.
- **Limits.** A site may refuse downloads for a while, or for the rest of the month when a project has used up what the
  site allows. rbench says so and does not go on asking. When a site needs more than a minute for an answer, rbench
  stops waiting for it.

**Find on a site.** A public site that runs Forgejo or Gitea has a list of its projects, and rbench can search it. Pick
the site: `git.gtahub.st`, `codefloe.com`, a site that one of your runners comes from, or "another site", whose name you
type. Type words or leave them out, and press "Search"; rbench asks a site nothing before that, and it does not search
while a benchmark or a timed run is on. "Show more" goes on. Many projects may have no releases, so one press reads on
until at least 50 more lines are there, or until it has read four more parts of the site's list, of 50 projects each.
rbench does not check who is behind such a site: add only what you trust. Most projects there are no runners.

- **What a line says.** The project's name, what it says of itself (shortened), its stars, its last change, and how many
  releases it has, pre-releases among them. "fork" is a project made from another one, "copy" one that the site keeps as
  a mirror or whose description says that it is a read-only copy or a mirror of an address elsewhere, and "archived" one
  that its owner has closed.
- **What is left out.** The site cannot leave out projects without releases, so rbench does it, as long as "Only
  projects with releases" is on. The line above the list says how many projects of the site were read and how many of
  them are left out for that.
- **Words.** They are looked for in names, descriptions and topics. A project must have all of them: the site searches
  for the longest one, and rbench looks for the others in what the site sends. When nothing there has them all, rbench
  asks for the second longest. A site does not look at who owns a project, but rbench does: type the owner's name
  together with a word of the project.
- **Order.** Newest change first, most stars first, or by name. When the site has more projects than were read, rbench
  asks it for the beginning of its list in the new order. Some sites sort names with capital letters first; rbench does
  not, so "Show more" can also add lines between those you see.
- **When the site does not answer**, what was read before stays, in the order you chose, and rbench says what is in the
  way. A new search gives up the one before it, and so does closing the dialog.
- **Look** opens "Download release" with the project's address and lists its releases. When it has only pre-releases,
  switch on "Include pre-releases" there. The list is still there when you come back to the tab.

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
GitHub, `static.rust-lang.org` and `crates.io` themselves. For a repository on another site, git reaches that site
instead and is told not to follow it to another host (`-c http.followRedirects=false`). A project that has a new name
there must be given under its new address, which rbench tells you. A project that keeps files in Git LFS, a separate
store for large files, cannot be built from such a site: rbench does not fetch them. The build runs with your rights
in a job object; the log streams into the dialog and into the runner's `logs\` folder; Cancel ends the whole build.
Nothing enters the library unless the program passes the inspection, carries the build id that was set, and its files
are complete. The build is named `src-<commit>-<flags>`. A failure is explained in plain words: linker missing (install
the Build Tools), DXC missing (Windows SDK), the lock file refused, a compile error at that commit, disk full, a file
blocked by an antivirus program.

When the source says that its program will ask for a version of the Direct3D 12 runtime that rbench does not have and
cannot download, rbench refuses it when you press "Check", before anything is downloaded, or at the latest before the
build begins. When the source does not say it for sure, rbench builds the program and looks then. In both cases add a
release that holds the program with its `D3D12` folder, or set the runner up with its own launcher or installer and add
its program from that folder with "Pick program".

A build that fails or is cancelled leaves the source and what was built of it so far in the library, because the next
try is much faster with it. That can be more than a gigabyte. The box of the build and "Left over from builds", at the
end of the Runners tab, say how much it is; **Remove** moves it to the Recycle Bin. What earlier versions of rbench left
is listed there too. A runner that has a build made here keeps these folders for its next **Rebuild**.

**Another Direct3D 12 runtime.** A runner works only with the version of Microsoft's Direct3D 12 runtime that it was
made for. Setup step 3 brings 1.620.2. When a runner needs 1.621.0 and has no `D3D12` folder of that version with it,
rbench downloads it from Microsoft's NuGet (`api.nuget.org`, 35.6 MB) while the runner is added, checks it as it checks
the first one, and puts it into the build as its `D3D12` folder. Every runner that needs it gets the same files, and it
is downloaded only once. You read of it first, with its size, its host and its licence: in the check of a picked
program, below the release you choose, and in the notice before a build. "Update", "Rebuild" and "Add new build" on a
card ask you when it turns out to be needed; if you say no, nothing is added and the builds you have stay.

### Profiles

rbench knows no runner by name. It reads a runner's program, never the name you give it, and flies every runner
of the supported family with one profile, `larp-generic`: the prefix the program itself uses, the log lines the
family shares, and the preset's settings checked against the program's own strings. A program that does not export its
Direct3D 12 version, does not import the controller library or has no prefix is refused: rbench says in plain words
why and what you can do instead, and gives the technical reason after "Details:". A runner that loads the
controller library too late for rbench's flight is refused on every tab: rbench cannot fly it on the camera
route, but you can still measure it with a [timed run](#timed-run-any-runner-played-by-hand) (see
[Troubleshooting](#troubleshooting)).

### Builds and actions

**Check for updates**, at the top of the tab, looks for updates of all your runners now, whenever the last look was: it
asks GitHub, or the site that a runner comes from, and sees whether a picked program has changed. Then one line says how
many updates there are, and which runners could not be checked and why; the badges on the cards follow. A runner that
was built from a commit has no updates, because a commit does not change. The button installs nothing, and it does not
look during a benchmark, a timed run or Play.

On the card are **Update** (or **Rebuild**, or **Add new build**), **Play**, **Open launcher**, **Builds** and **Open
folder**. "More" holds **Rename**, **Main save**, **Launcher** (once the runner has one), **Play once**, **Clear cache**
and **Remove runner**. The table that "Builds" opens has **Set default**, **Apply NVIDIA profile** and **Remove** below
each build.

- **Update** (release) adds the newest release as a new build; the old build stays. If all you have is a pre-release
  of a later version, it adds nothing: Add runner takes the older release. Of an author who publishes only
  pre-releases rbench does not know which is the newest: the card says "updates not known", and you add one with Add
  runner, Download release, "Include pre-releases". **Rebuild** (source) builds the newest commit of the branch or tag,
  or the newer release tag that rbench found, reusing the build folder. **Add new build** (picked program) adds the
  program at its original place again. A card whose badge names an update has the button for it. rbench also looks for
  updates when it starts, at most every 6 hours and never during a run, and never installs one by itself; when a
  publisher replaces a release's file under the same tag, the next update is a new build with a warning.
  A newer release can have the very same file as one you have. Then there is nothing new to measure: the card says "up
  to date" and, for example, "v3.2.0 has the same file as v3.1.0", and neither Update nor "Download and add" adds a
  second build. rbench knows this from the SHA-256 that GitHub gives; where it gets none, as from another site, the
  card offers the release, and Update finds out. When a publisher goes back to an older file in this way, the build you
  have of it is the newest program: press "Set default" on that build to use it.
- **Set default** picks the build a run uses when you do not choose one.
- **Rename** changes the name shown everywhere; runs keep the runner's id (a short ASCII name made when it was added).
- **Remove** (a build) and **Remove runner** move the folders to the Recycle Bin; runs made with them keep their
  results. The saves and settings of a removed runner stay too: add it again from the same address, or pick the
  same program again, and it goes on with them. Another runner of the same name does not take them over. The launcher
  that rbench took for the runner goes to the bin too, with everything in its folder, unless a save or the game file
  that rbench uses is in it.
- **Clear cache** moves the runner's shader cache to the Recycle Bin; the next start of each build is slow again
  while the runner rebuilds it. As with everything in the bin, the drive has the room back when you empty it.
- **Apply NVIDIA profile** (NVIDIA cards): some runners want more of the driver's memory for shaders (the "shader
  heap") than NVIDIA gives a program by itself. Without it they can be slower or crash, and some open a box about it at
  their first start. Runners started with standard rights cannot set it. This action runs the build's own `nvprofile`
  command once with administrator rights (one prompt) and says what it did: set, nothing to do, failed, or needs
  administrator rights. A runner's own box may write the command in another way, for example `nv-profile --mb 2048`; a
  program that knows `nvprofile` too is served all the same.
  - *Where rbench offers it:* at the end of "Add runner", in setup step 6 and in the preflight on the Run tab, for a
    build it was never applied to, and when the runner said last that it was not set. You can go on without it.
  - *Whether it is set:* a program whose own help says that it can tell (`nvprofile --check`) is asked, without
    administrator rights and without changing anything: when you press "Apply NVIDIA profile" (when it is set already,
    there is no prompt), and just before Play, "Play once" and each run. When it was not set before a play, rbench asks
    once more after it, because the runner's own box may have set it. Of other runners rbench knows only what it did
    itself.
  - *After an update:* NVIDIA's driver keeps the setting under the program's file name, whatever folder the program is
    in. So it still holds after an update that keeps the name, and also for the same runner installed elsewhere. It can
    be lost when a new version's program has another name (some runners set it for all their names at once), and it is
    lost when NVIDIA's driver is installed anew with its settings reset (a "clean installation"). A new build can also
    ask for more than the one before. So rbench offers it again for each new build and says when another one has it.
- **Play** starts the runner with your own game; the menu asks which save to play on
  ([Play and your saves](#play-and-your-saves)).
- **Open launcher** starts the runner's own launcher, a program that many projects have for setting the runner up and
  starting it. The first press looks for one and asks you; from then on the button starts it, as a double-click would.
  rbench gives it no save and no options, does not watch it, and leaves it open when you close rbench.
  - *Where it comes from:* rbench looks into the release that your build came from. When a launcher is in it, rbench
    unpacks the whole release once more, into a folder for the launcher alone. When the project publishes the launcher
    as a file of its own, rbench names the file, its size and the site, and downloads it after your yes. When you have
    one on this PC, press "Use the one I have" and choose its `.exe`: rbench makes no copy and starts it where it is. Do
    that when you use this launcher already, because some keep their settings in one place for all their copies.
  - *Your decision:* it is a program of the runner's project, not a part of rbench. None of those we looked at is
    signed, so Windows may warn that it does not know the publisher. Start it only when you trust the project.
  - *When it wants to install itself,* you may let it. Then press "Launcher" under "More", "Use another" and "Use the
    one I have", and choose the installed one.
  - *When it asks for the runner's program,* give it the one that it brought or installed, never one in rbench's
    library: a launcher may change the files, and that would change what you measure.
  - *Its save:* a game you start there plays on the launcher's own save. To go on with that save here, quit the game,
    press Play and pick it there.
  - *Updates:* "Update" on the card changes only the builds here. A launcher that cannot update itself: press "Update",
    then "Launcher" under "More" and "Use another".
  - *"Launcher" under "More"* says which one the button starts and how much room rbench's copy takes, opens its folder,
    takes another one, or removes it. rbench's copy then goes to the Recycle Bin with everything in its folder: its
    settings, and game files that it put there. When a save or the game file that rbench uses is in the folder, it
    stays. When that is not in it any more, it goes the next time you take or remove a launcher, and rbench says so
    first. A launcher that you chose stays where it is.
  - *Before a benchmark* close the launcher: it could update itself or start a game during the run. The list before the
    start warns you. A [timed run](#timed-run-any-runner-played-by-hand) can record a game that you started there.
- **Your settings in a benchmark:** set the graphics in the runner's own menu while you Play, quit, and pick "My
  settings from <runner>" as the preset on the Run page. rbench gives the same settings to every runner of that job
  and warns when a runner does not take one. Such runs are ranked only against runs with exactly the same settings. A
  few options stay as the benchmark needs them (output size, frame rate, frame generation off), and settings from the
  game's own graphics menu are not included.
- **Main save** lists the backups of the main save and of this runner's own save, restores one, and opens the folder a
  save lies in.
- **Play once** starts the build normally, for a profile or a save. You choose what it starts with: a new
  game, a copy of the benchmark save (you stand where the flights start), or a copy of a save from a folder. The game
  always plays on a copy in the play's own folder, so neither the benchmark save nor the folder you picked is changed.
- **Open folder** opens the runner's library folder in Explorer.

### Play and your saves

You have one **main save**, and every runner can play on it: stop with one runner, press Play on another, and go on where
you were. The menu of "Play" has the save picked that you last chose for this runner, so Play and then Enter goes on. It
offers what is possible now:

- **Continue my main save**, with its title, its date and the runner that played it last.
- **Play another save** ("Play a save I have" when there is none yet): a save that rbench found on this PC, another
  runner's own save, an earlier main save, or a save from a folder (the folder `7952987A`, the one that holds it, or one
  a little above). It becomes the main save. rbench makes a copy and leaves the original alone.
- **Start a new game**, which becomes the main save.
- **Keep a separate save** for this runner: only this runner plays on it. It starts from the main save, another save or
  a new game. Once there is one, the menu has "Continue" for it, and the runner stays on it when the main save changes.
  Someone who used Play in an older rbench has such a save for each runner. They go on as before, and "Make it the main
  save of all runners" copies one for all of them. From then on the menu has the main save picked, until you choose the
  runner's own.
- **Go back to a backup**, of the main save or of the runner's own.

When another save or a new game becomes the main save, the one before stays whole, with its backups, as an "earlier main
save". You find it under "Play another save", and rbench never deletes it by itself.

**Settings.** Each runner keeps its own settings (graphics, keys), whichever save it plays, because runners do not take
the same ones. For that reason rbench takes only the save from a folder, not the runner's settings that lie beside it:
set the graphics once in the runner's own menu. What you set in the game's own menu goes with the save.

**Backups.** rbench makes a backup before each session and before it goes back to another backup. It keeps the last 15
different ones of a main save (fewer when they are together over 3 GB) and the last five of a runner's own save (1 GB).
A backup holds the saves and the game's other files (`storage\`), but not a `storage\` of more than 100 MB. That of a
runner's own save also holds the runner's settings, and they go back with it.

When a save is missing or cannot be read any more after a session, rbench says so when the game has ended and in the
menu, and "Go back" brings back what was there before that session. A save that you deleted in the game yourself is named
too: then there is nothing to do, and rbench does not say it again after the next session. For a save that cannot be read
it goes on saying so, keeps the last good backup, and marks the later ones as damaged.

Benchmarks never use these saves, and the saves stay when you update or remove a runner.

#### Where rbench looks for saves

The menu of "Play", and step 7 of the setup, list the saves rbench finds on this PC, the newest first, each with its
title, its date and the folder it lies in, so that you can tell two launchers apart. In the menu a game that has only
just begun, and the backups a launcher made, come after the others. rbench looks

- where its own runners and "Play once" keep their data, and in the folder `data` beside a program you picked;
- in the folder of a launcher that you open from rbench;
- a few levels deep in the folders where Windows programs keep what is yours: `%LOCALAPPDATA%`, `%APPDATA%`, Saved Games
  and Documents, and in the folders of the programs you picked;
- in the folders you once chose with "Browse" or "Import a save from a folder". rbench remembers the last eight.

It only reads there. It leaves out caches, the folders of Windows and of browsers, and what OneDrive keeps online only,
because Windows would have to download that first. It searches nothing while a benchmark or a game that "Play" started
is running. On a PC with a slow disk the first look may not be through when the menu opens; the menu says so then, and
has the rest when you open it again. It says so too when a folder does not answer, for example on a network drive that
is off: the other saves are listed all the same. A save that lies somewhere else, for example on another drive: take "A
save from a folder" once, and it is in the list from then on. The folders rbench found are kept in `save-folders.json`
in the data folder and go nowhere else.

To use your main save in a launcher, open the save's folder ("More", "Main save", "Open folder") and copy `7952987A`,
which lies there in `data`, into the launcher's data folder yourself. rbench does not do that for you, because it never
writes into another program's folders.

## Lab testing

The runners the PortWatch Lab is testing now. The Lab is a community tracker that collects players' test reports; it
has no connection with rbench. Its list is read from its site when you open the tab, kept for 15 minutes, and read
again when you press Refresh (at most once a minute). Nothing is sent, and nothing is read while a benchmark or a
recording runs. When the site cannot be reached, the last list rbench read stays on show and a line says why.

**Playable** shows the builds testers get to play with, which are the ones worth measuring; **Wants testers** those
the Lab still asks reports for; **In my library** those you have (found by the repository, or by the name where the
Lab gives no repository); **All** the whole list. Each card shows the Lab's score, how far testers get, the
frame rate, the number of testers, how many more are wanted, and what testers with a graphics card of your kind
report. These are the Lab's figures from other people's PCs, not measurements of rbench. "Under review" means that
many new accounts reported on the build and the Lab's staff are checking.

Anyone can put a runner on the list, and rbench checks none of them: get only what you trust.

- **Get it** opens "Add runner" with the repository filled in: pick a release, or build it from source when the
  project has no release for Windows. An address on another site than GitHub is shown as text to copy, and that site is
  asked nothing before you press "Look up". When the list names no repository, download the runner yourself; **Add a
  downloaded copy** then picks its program.
- **Test it** opens the steps to a report:
  1. **Start the game.** Play starts the runner in your library with your save, as on the Runners tab. Starting
     it yourself works too, also with a runner that rbench cannot add.
  2. **Record it.** The timed run (see [below](#timed-run-any-runner-played-by-hand)) with the Lab's standard
     switched on and the build's name as the label. It finds a runner of your library by itself once it has a
     window; any other program you pick in the list. If Play started the game and frame generation is on, rbench
     says so before it records: the Lab's standard allows none.
  3. **Report it.** Your recordings of this build, each with its numbers for the Lab's form, and a link that opens
     the form in your browser. You fill it in and send it yourself.
- **Fly the camera route**, at the end of that page, opens the Run tab with this runner ticked, to compare it with
  your others under equal conditions.

## Run

### Before start

The card says how long the job will take and what the ticked runners will not have in common: a setting one of them does
not take, the Streamline layer that only some of them load, weather that changed in a runner's last flight, or, for a
rainy flight, a runner that may show no falling rain. rbench knows this from each runner's newest run or from its
program; what it cannot tell, it does not say.

- **Runners and builds**: tick the runners, and the build of each.
- **Preset**: `a` (4K output, DLSS Quality, the default on NVIDIA), `b` (4K output, the title's own upscaler, the
  default elsewhere), `a-taa1` (preset a with the title's temporal anti-aliasing field at 1 everywhere), or "My
  settings from" a runner ([Builds and actions](#builds-and-actions)).
- **Zones**: 1 to 6. All six take 449 seconds of flight; zone 1 alone is a short check.
- **Weather**: sunny (the route's own), overcast, fog or rain, for the whole flight. Runs are ranked only with runs in
  the same weather. The game by itself shows a rainy sky with few or no drops; rbench switches the falling rain on in
  every runner that has a switch for it, and says so before the start when one has none.
- **Repeats per runner**: 3 by default. The comparison takes the median of a build's valid repeats, and their spread
  is the noise a lead must clear.
- **Warm lap before measuring**: on by default. Without it, runs often fail `clean.pipelines`.
- **Screenshots**: off by default. Three pictures of every zone, taken in the warm lap so that the measured lap is not
  disturbed; they need the warm lap. Each shows what the screen shows where the game is, in full size, so leave the
  game in front and keep pop-up messages off. When a window of another program lies over the game, rbench takes no
  picture and the run's page names that program; an overlay tool that is open counts too. What the game and the runner
  draw on top (messages, the map, a frame counter) is on the pictures too. A picture of a 4K window takes one to two
  megabytes, and a run of all zones has 18. The first run of a new build still prepares its graphics in the warm lap,
  so parts may be missing on its pictures: compare those of a later repeat.
- **Run order**: interleaved (each runner once, then again) or grouped by runner.
- **Label** (optional): free text stored with every run of the job.
- **Advanced**: the flight hook (hook pack, the default, or the VISE fallback once downloaded) and the input
  (virtual controller, the default, or the runner's flight script). **Streamline** says whether NVIDIA's Streamline
  layer is loaded: as each runner does it (the default), or at every start in a runner that has a switch for it. Without
  frame generation some runners leave it out, because it costs a little speed. Some cannot load it then at all. Runs
  made with "at every start" are ranked only against each other.

The plan below the choices lists the runs in order, a time estimate and the preflight of each runner: game file, work
folder, title profile, benchmark save, hook pack, frame capture, runner build, its host folder and its shader cache,
display on and shown, no other runner or build running, no other run holding the data folder. The estimate takes
each build's last measured start-up, 1,145 seconds per six-zone run with the warm lap, and more for the first start of
a build that never ran (its runner prepares its shaders first). It also says when the first flight of a runner will
probably not count, because its shader cache is still empty. On an NVIDIA card the preflight offers "Apply NVIDIA
profile" for a build that may need it ([Builds and actions](#builds-and-actions)); this is a hint and stops nothing.
When something in the list prevents the start, for example a game that is still open, put it right and press "Check
again". A runner that is still running without a window, because it hangs, has to be ended in Windows' Task Manager:
look there, under "Details", for the number that the list gives as "process".

### Running

One administrator prompt appears for the capture helper if this app session has none yet. Then for each run: the run
folder is prepared, the capture starts, the runner starts, rbench presses accept until the game is in the world,
then flies each zone (teleport, 14 seconds of warm-up, the flight), with the zone timer and the runner's warning lines
on screen. Do not touch the mouse or keyboard, and keep the game on a screen. rbench's measured frame rates come
when the run ends. While a run flies, the **Advanced** tab shows what the game itself reports, about every 5
seconds; open it before the game is on screen and leave rbench alone after that.

The first start of a runner makes its shaders before the game loads. That takes 10 to 15 minutes, on some PCs longer;
the page says so and how many are left. rbench waits as long as the runner gets on with them, up to an hour in all. A
start that gets no further for 20 minutes ends the run, and the run says how many shaders were left.

**Stop** asks for a confirmation, then closes the runner's window, waits up to 20 seconds, stops the capture and marks
the run aborted; the remaining runs are skipped. **Force stop** can be used 60 seconds after Stop and ends the runner
at once. rbench also aborts a run by itself when another runner from your library is started on the PC, by you or by a
launcher. It tells one by the file name of its program and by what that file is, so another program that only has the
same name does no harm. A runner whose program is in no build of your library is not noticed. The list before the
start knows it only when it lies in the folder of rbench's copy of a launcher.

### Finished

Each run with its verdict, the mean of zones and links to its page; "Compare these runs" opens them in Compare. A
run that failed or was stopped goes along: Compare names it among the runs left out, with the reason.

### Timed run: any runner, played by hand

Below the job form. A timed run records a game that is **already running** for a fixed time while you play. rbench
starts nothing and puts nothing into the game: no hook pack, no route, no save and no settings. It therefore works
with every runner, also one rbench cannot fly.

1. Start the game the way you always do, or with Play on the Runners tab, and play until you are where you want to
   measure. While a game that Play started is running, only that game can be recorded.
2. In rbench pick the **program to record** (the programs that have a window are listed; "Look again" reads the
   list anew). A runner of your library, or the game that Play started, is picked for you; any other program you
   pick yourself. Name the **scene** you are going to play (a suggestion or your own name), and choose how long to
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
- **Frame generation** makes pictures up between the ones the game draws, and a timed run counts them all: the frame
  rate then looks about twice as high. Of a game that rbench's Play started, rbench reads in the game's log whether
  it was on: the run then says so, and Compare does not rank it against a run without. Of a game you started yourself
  rbench cannot tell.
- Compare shows timed runs together only when they name the same scene and the same length; a timed run is never
  ranked against a flight.

#### A report for the PortWatch Lab

The PortWatch Lab is a community tracker that collects players' test reports. rbench sends nothing to it; it only
prepares what its "Report a test" form asks for, and you fill in and send the form yourself.

- On the timed-run card, switch on **I play to the PortWatch Lab's testing standard** and name the upscaler you
  use. The card shows the Lab's rule (a 4K output rendered at 1440p through an upscaler on Quality, ray tracing on,
  no frame generation, no driver upscaling). You set this in the game yourself, and rbench records that you said so.
  If rbench's Play started the game, rbench also reads in the game's log whether frame generation was off, how large
  the picture was, and at which size DLSS drew it; it cannot check the rest. Such a run records 120 seconds unless
  you choose otherwise, and at least 70, because the Lab reads a frame-time log only from a full minute of frames.
- The run's page then has a card **Report for the PortWatch Lab** with the numbers to type into the form (average,
  lowest and highest frame rate, the 1% low as the Lab works it out, the game's peak RAM) and what stands in the
  way, if anything: too short, a frame of 5 seconds or more, an invalid run, or something in the game's log that the
  rule does not allow. A desktop that was not 3840x2160 is a note there.
- **Save the frame-time log** writes `<run>-lab-frames.csv`: the recorded frames in PresentMon's column names, with
  the program's file name and nothing else of your PC. Pick that file in the Lab's form; its server works the
  frame rates out again from it, and one recording backs one report.
- The Lab also asks for a 4K screenshot with a frame-rate overlay, which is yours to add. Video memory is shown
  when Windows reports it for the game; if not, read it from an overlay or Task Manager.

The card also appears on a timed run started without the switch, with a note to send it only if you played by the
rule.

## Results

The history lists every run on this PC: date, runner, build, preset, zones, label, verdict and mean of zones,
with filters for runner, preset and verdict and a label search. A run that failed or was aborted says so in the
verdict's place, here and wherever runs are listed.

A run's page shows:

- the **figures**: mean of zones, 1 % low, median frame time, p99, frames over 100 ms, worst frame;
- the **verdict** with the counts of passed, warned and failed checks, and every check that did not pass, in plain
  words with what it expected, what it found and where. A run that failed says first what happened and what you can
  do; what the logs said is under "Details";
- the **zone table**, a **frame-time chart** per zone (mean and worst per short time slice, with the long frames
  marked) and a **frame-time histogram**;
- the **memory** the game used in the measured lap: video memory, RAM, and how full the graphics card was with all
  programs together. A card that is nearly full gives a warning, because it can make a game stutter;
- the **screenshots**, when the run took any: click one to see it large;
- the **conditions** the run was made under: those that must match for a comparison, those that should ("should
  match"), and those that are information only;
- the **capture** (how PresentMon ran) and the run's **files**.

Actions: Add to comparison; Edit label; Export (Markdown, CSV or JSON, without folder paths, user or machine name, the
game file's hash or the profile id); Show report (`report.md`); Open folder.

An invalid run is shown but never ranked. Most invalid runs can be avoided with the warm lap, or with a fresh start of
the PC when something else was busy.

## Compare

Ticked runs are compared; with none ticked, rbench takes each runner's last job that has a valid run, with all its
repeats ("Last job of each runner"), as Home's "Latest comparison" does. A runner's run that failed in one of these
jobs comes along, unless the runner has flown a valid one since. Timed runs are left out of that as long as there is
a valid flight, and runs that started a new game as long as there is a valid flight from a save. The rules are in
[how rbench measures](method.md#9-comparing-runs); in short:

- **Banner.** "Comparable.", "Comparable, with caveats." or "Not comparable as a whole.", with the conditions in three
  groups: blocking differences (they stop a ranking), caveats (named beside the lead), information. "Show conditions"
  lists the conditions that are the same in all runs.
- **Ranking.** One row per runner build: rank, runner, build, the median of its valid runs' mean of zones, valid runs
  out of all, repeat spread, the difference to the leader, the median frame time and the 1 % low. Builds that cannot
  be ranked with the others are outlined and listed with the reason.
- **Runs left out.** Each with its runner and repeat, and why: it was invalid, it failed, it was stopped, its
  conditions differ from the build's other repeats, or its job was stopped before it was flown. They count among
  "all" in "valid runs out of all": a build with one good and one failed run reads "1 of 2".
- **Lead sentence**, for example "X leads Y by 6.1 % in the mean of zones; Y's median frame time is 5.8 % longer:
  beyond the 3 % noise rule", or "no lead: ... within the noise". A build whose repeats spread more than 3 % gets a
  warning; one valid run means its spread is not known. A setting of the preset that one of the runners does not know
  is named there too: that runner flew without it.
- **Charts.** The mean of zones per build, the frame rate per zone (grouped bars) and the repeat spread (one dot per
  run; hollow for an invalid run or one left out). Each has a legend, a tooltip and a table view.
- **Memory.** The most video memory and RAM each build used in the measured lap. It never decides the ranking.
- **Screenshots**, when a compared run has any: choose a place and two runs, and drag the line to go from one picture to
  the other. "Full size" shows them pixel for pixel. The two can be of different runners, builds or settings. Black bars
  that a runner draws around its picture are cut off first, so that the same place lies on the same place.
- **Include invalid runs** adds invalid runs to the medians (off by default). **Export report** writes the comparison
  as Markdown, CSV or JSON.
- **Runs that do not record a condition**, for example the weather in an old run, can still be ranked; the banner names
  what is not recorded. Such a run never brings two builds together that differ in that condition: a flight whose
  weather stayed and one whose weather changed on the way stay apart, whatever else is in the comparison. When several
  groups of builds are equally large, nothing is ranked, and the reason is said.
- **Runs that started a new game** (made on the command line: [Flying without a save](#flying-without-a-save)) are
  never ranked with runs that started from a save. Two of them are ranked together only when the same flight file
  flew both. Compare such runs with this version of rbench or a later one: an older rbench does not know them and
  can rank them with the others.

## Advanced

The Advanced tab is for looking closer. It is as wide as the window and has two views, chosen with "Show" in its
head: **Runs** and **Live**. The Runs view says of itself: "Every run and every zone in one table, each flight frame
by frame, and runs laid over each other. Select a row of the table below to see its frames." On the right of the
head are "Base" (what every change on this page is worked out against), "Layout" (**All**, **Chart** or **Table**)
and "Page settings". This tab shows a change against a base and never ranks: Compare does.

**All runs and zones** is the table. "Rows" gives one row per run (**Runs**) or one per zone (**Zones**). A timed
run recorded a scene you named and no zone of the route: its row shows the scene ("Beach") where a flight's row
shows its zones.

- **Columns.** 18 columns are shown at first. "Choose columns" lists all there are, in seven groups (The run,
  Speed, Smoothness, Memory, Shaders, Run health, Settings): tick what the table shows, and move a column with
  "Up" and "Down"; "Use the usual columns" brings the first 18 back. Point at a column head to read what its
  figure means and whether higher or lower is better.
- **Sorting.** Click a column head to sort by it, and again for the other way round; Shift and a click adds a
  second or a third column. rbench sorts all rows that match, not only the rows shown.
- **Filters.** "+ Add filter" asks for a column, a condition and a value, for example "Stutters is at least 1".
  Every filter stands as a chip that can be changed or removed. "is exactly" finds the figure as the table shows
  it: "Frame rate (fps) is exactly 65.18" finds the row that reads 65.18. A day is a day of your PC's own time, and
  "Date is until 2026-12-24" takes in all of it. The search field finds a label, a build or a runner.
- **Filter sets.** "Filter set" holds five sets of rbench ("All runs", "All zones", "Stutters first", "Shaders
  being built in the measured lap", "Slower than the base") and up to 30 of your own: "Save set" keeps the filters,
  the kind of row, the sorting and the columns under a name. The name reads " (changed)" when the table no longer
  equals the set.
- **How many rows.** 200 rows are shown, "Show 200 more" adds the next 200, up to 1,000; narrow the filters to see
  the others. Stutters, the time lost to stutters and unevenness need every frame of a run. Where rbench has not
  read a run's frames yet the cell shows `-`, and "Read the frames of 5 runs" reads them (not while a benchmark
  or a game runs).
- **The selected row.** Click a row, or use Up and Down, to select it; the chart follows. "Add to chart", "Use as
  base" and "Open in Results" work on the selected row.
- **What a row can say besides its figures.** The verdict of a run whose rbench was ended in the middle of it (the
  PC crashed, the program was closed hard) reads "did not end"; its frames can still be looked at. A note under
  the filters says so when folders of the runs folder are not listed: a run folder's name has only letters,
  digits, `.`, `_` and `-`, and a copy made in Explorer ("... - Copy") has a blank. Rename such a folder to see it.

**The base, and the change against it.** "Base" is "The build before (same runner)" at first. The other choices
are "The run before (same build)", the selected run and the selected run's build. A build as the base is what
Compare takes for a build when no run is ticked: the valid runs of the build's last job that has a valid run, and
the median of their figures ("build alder v1.0.0, median of 3 runs"). An older job of the same build does not
count, as it does not in Compare. A change is 100 x (figure - base) / base, and it always has a sign and a figure:
a triangle that points up is faster, a triangle that points down is slower, two level bars are about the same
("within the noise", or "no clear change" when the frame rate moved and the median frame time did not move with
it). A change under about 3 % counts as the same: faster and slower are called by Compare's 3 % rule, which
measures the faster of the two against the slower, so a row that shows -2.9 % can read "slower". A change also
counts as "within the noise" while it is inside what the base's own runs differ by, and the words then say so
("within the noise (+13.2 %): the base's 3 runs differ by 32.6 %"). The tag "differs" with a hollow sign marks a
pair that Compare would not rank together; point at it to read why. In "Newest runs" the hollow sign stands alone.
The word, and with it the sign, judges the frame rate, and the sign stands in the frame rate's own column alone.
The columns "Median vs base" and "1 % low vs base" show their own figure with its plus or minus and no sign, and
their words name it: "1 % low 18.0 % lower than the base's; by the frame rate: 9.8 % faster than the base". "Page
settings" can show the changes with "No colour".

A `-` is a figure that is not there. Point at it to read why, where rbench knows the reason: "This run has no
results: it ended early.", or "rbench has not read this run's frames yet."

When the run that is the base is no longer there (its folder was deleted), or the build that is the base has no
valid flight, a line above the charts says so. Every change is then shown against the build before until you
choose another base, or take the build before with the button in that line.

**Frames of one run** draws the flight of the selected row.

- **Candles or Line.** "Each candle is one second of the flight: the thin line runs from the shortest to the longest
  frame, the box holds the middle half, the tick is the median (half of the frames were shorter). A filled box
  holds a stutter. Shorter is better." A candle is one second in a zone. The whole run is drawn in longer
  stretches (5 seconds for a run of all six zones in a wide window), a zoomed window in shorter ones, and the
  card's sentence always says how long a candle is. "Line" draws the median with the middle half as a band and
  the longest frame as a thin line. Zoomed in far enough, the chart shows single frames: every dot is one frame,
  a larger dot is a stutter, a hollow dot a frame that never reached the screen.
- **Scale.** "Usual frames" fits the usual frame times; longer frames are cut off at the top and marked. "Everything"
  reaches from 0 to the longest frame. The numbers on the left are ms; the numbers on the right are the same grid
  lines "as fps" (1000 / ms: 20 ms is 50 fps).
- **Reading and zooming.** Point at the chart, or click it and use the arrow keys, to read a second: the read-out
  above the chart then says in words how many frames it had, the longest and the shortest, the middle half, the
  median, the stutters and the time they took. `+` and `-` zoom (the keys or the buttons), and so does the mouse
  wheel after a click on the chart: one notch of a wheel is a fifth, a touchpad zooms as far as the fingers move.
  Drag the chart to move sideways; a sideways move on a touchpad, or Shift and the wheel, does the same. "Show
  all" (key `0`) shows the whole time frame again.
- **Time frame.** "One zone" is the measured pass of the zone, in seconds since the pass began. "Warm lap" is the
  same zone in the warm lap, marked "warm lap: not measured": its frames help to find a fault and never enter a
  figure. "Whole run" is every frame of the recording in minutes and seconds since it began; its shaded parts
  are not measured (loading, the warm lap and the waits between zones). A time frame that has no frames for the
  zone in view cannot be chosen, and its button says why ("The measured lap of this zone was not flown."). A run
  that failed or was stopped before a pass was over is shown in the whole run, which still has its frames.
- **A timed run** has no zone and no warm lap. Its card names the scene, its time frames are "Recording" and
  "Whole run", and "Start of this run" counts from the start of the frame capture: the countdown, then the
  recording. A timed run keeps no log of the game, so the game's own reports and hitches are not marked.
- **Marks.** A letter above the chart marks what happened at that second: **S** shaders being built, **H** a hitch
  the game reported, **W** a draw that waited for a shader, **D** parts of the picture left out, **E** an error
  report in the game's log, **!** a warning, **C** the route changes the game's clock, **P** a picture taken, **N**
  rbench's own note, and a dot for the steps of the start and the end (whole run only). Marks that lie close
  together share one box: it shows their letter when they are of one kind, else how many they are ("2", "4"),
  and pointing at the box reads each of them. Dotted lines are the quarters of the zone. `~` before a letter or a
  number means "About here": the moment is known only to about a tenth of a second. The legend names what is in
  view; click a kind there to switch it off or on. A mark shows none of your folders, and rbench's warning that a
  window of another program lay over the game does not name that program here: it ends "a window of another
  program lies over the game; harness.log names it". The warning that the game was not in front ends "harness.log
  says what was in front".
- **Lower charts.** Six can be ticked under the chart, each on the same time line: "Stutters" (the time lost to
  stutters), "Never shown" (frames that never reached the screen), "Shaders being built" (the game's own reports),
  "Video memory", "RAM" and "Frame rate" (the line is what rbench measured, the grey lines are the game's own
  reports).
- **Longest frames, and the start.** "Longest frames of this zone" lists the ten longest frames of the zone as
  buttons such as "175.0 ms at 27.26 s"; one moves the read-out line to its second. In "Whole run", "Start of
  this run" lists the steps of the start and how long each took.
- **Table.** "Table" in the card's head shows every value of the chart, and of the lower charts, as rows.

**Runs on one chart** lays up to four runs of one zone over each other: select a row and choose "Add to chart",
and the chart goes from "One run" to "Several runs". Every run has its runner's colour, a letter from A to D, a
marker of its own shape and an entry in the legend. The chart draws the median frame time of each second, one line
per run; the same second is "about the same place" on the route in every run. A run whose camera checks did not
pass or are not known has the tag "place not proven", and so has a timed run, which is played by hand: the same
second is not the same place in it, and the card says so. A run that is not valid shows its verdict, and one that
Compare would not rank with the base run has the tag "differs", with the reason. Under the lines, one chart per run
shows its difference to the "Base run of the chart", second by second ("Above the line B is slower"). "Seconds that
stand out" first says the usual difference ("B against A: usually faster by 1.8 ms.") and then lists the seconds
that are far from it; select a row to move the read-out line there.

**Watched runs**, beside the chart, are runs you keep an eye on. "Watch" puts the selected run on the list (50 at
most), "Stop watching" takes it off, and rbench keeps the list. Each row shows the run's frame rate, its change
against the base and a tiny line: the median frame time along one zone of the measured lap. All lines share one
scale: a flatter line is a steadier run.

**Newest runs**, beside the chart, lists the 30 newest runs, each against the run before it of the same build; a
timed run is set against none. A hollow sign marks two that Compare would not rank together.

**Rows: Map** shows the table's runs as a map of zones against runs: each cell is the change of the zone's frame
rate against the base, in percent. The colours change at about 3, 6 and 12 %. A cell that compares runs whose
conditions differ has no colour and a dashed edge; an empty cell is a zone the run did not fly, or one of a run
without results; `-` means there is nothing to set against. Point at either to read which it is. When no cell has a
figure, a line above the map says what each run is set against and what is missing. A timed run has no zones: its
row is empty but for its own change under "Mean of zones".
The figure stands in every cell, so the map can be read with "No colour" too: the cells are shades of grey then,
the key says "the shades change at about 3, 6 and 12 %", and the sentence above the map says "A cell that compares
runs whose conditions differ has a dashed edge."

**Live** shows what is known while a run flies; nothing in it needs a click. Its banner says: "Do not click in
rbench while a run flies: the game must stay in front, or the run gets a warning. Put this window on a second screen
before you start." Seven tiles show which run of the job is on, the zone that is being flown, how far the pass is
and about how long the job still takes, the game's own frame rate, how many shaders are being built, the hitches in
this pass, and the game's video memory (read in the measured lap only). Before the first flight the second tile
reads "Starting", between two flights it names the zone that comes next ("Zone 2 next"), and at a run's end it reads
"Flights over". The chart "This pass, live" draws the game's own figures, as the game reports them about every 5
seconds: one grey level line for each report and a thin line up for a hitch. A hitch has the mark **H** and a draw
that waited for a shader the mark **W**, each with its length in ms ("H 140"). "Table" in the chart's head lists
every report, hitch, shader wait and memory reading of the pass, and a line under the chart says how often this view
asked rbench. "Passes of this run" lists every pass with the game's own figures; the pass that was being flown
when a run was stopped reads "stopped", not "failed". rbench's measured figures and the verdict come when the run
ends. When the job is over the last run stays on screen under "The job is over: 3 of 3
runs flown.", the chart's head reads "The pass that flew last", and "Show its runs" lists the job's runs in the
table. When not every run flew to its end the line counts as the Run tab does: "The job is over: 0 of 2 runs
complete; 2 failed." The view follows only the flights of a job started in this window. It does not follow a timed
run or Play once: while one of them runs it says so and shows no run. "Open the live view when a job starts" in
"Page settings" is off at first: "Then no click is needed after Start: rbench shows this tab's live view by
itself."

A run shows no measured frames while it flies. The chart's own sentence says why: "The frame file cannot be read
while the recorder writes it. Measured frames come when the run ends." That is so with every kind of frame capture,
no setting changes it, and it is no fault of the run: PresentMon, which records the frames, shares its file with no
other program until it stops. rbench does not read the frame file before that.

Only fake mode (see "Fake mode" below) can show measured frames during a run, and only when its made-up frame file
grows while the run flies (`RBENCH_FAKE_GROW=1`). "Page settings" then has one more switch, "Measured frames while a
run flies", off at first: "Fake mode only. With this on, the Live view also shows measured frames while a run flies:
rbench reads the newest part of the frame file about once a second. The table's column “Frame file read during
the run” shows which runs were flown with it." Under it stands: "A real run cannot show them: the frame file cannot be
read while the recorder writes it, so its measured frames come when the run ends." The measured frames are a
preview, one candle a second in the runner's colour under the grey lines; the last second of a run is not shown
live. A real rbench has no such switch, and a switch left on in fake mode changes nothing in a real run.

**What an older run lacks.** A run made before this version has no memory readings: its two memory charts say "This
run kept only the highest values of its memory. Runs made with this version of rbench keep a reading every 2
seconds of the measured lap." For a run whose frame file was never read the table says "rbench has not read this
run's frames yet."; selecting the run reads them, but not while a benchmark or a game runs. "This run has no
frame file." means that there are no frames to show: the run's figures are in the table. A run folder that came
from someone else, or was changed by hand, can hold something rbench cannot use. The chart's place then says "A file
of this run holds something rbench cannot use, so its frames cannot be shown (logs\api.log says what)."; when only
the marks are lost, the same is said of them under the chart. The other runs are not touched by it.

**Where it is kept.** The page remembers how you left it: columns, sorting, filters and filter sets, the chart's
choices, the base, the layout and the colours. rbench writes that to `advanced-page.json` in the data folder half a
second after a change, and not while a measured lap is flown. "Reset this page" in "Page settings" starts again.
What the tab works out from your runs lies in `cache\advanced\` in the data folder and is safe to delete; rbench
never changes a finished run's folder for it.

## Settings

Changes apply at once; nothing here is sent anywhere.

- **Folders**: the runs folder, the runner library and the snapshots, with their sizes and the path rule, and the
  main saves when you chose a folder. "Move" moves the runs or the library to another folder after a confirm: rbench
  copies, verifies, and only then switches; Cancel or a failure changes nothing.
- **Frame capture**: the backend (Automatic; Helper, with the administrator prompt; Direct, when rbench itself runs
  as administrator), its state, PresentMon's version, signature and hash, and "Clean up" for a capture session an
  earlier run left open.
- **Flight**: "Verify" beside "Hook pack" checks every file of the bundled hook pack; "Download" beside "VISE
  fallback" fetches the optional second hook (MIT) after a confirm; the state of each runtime, with "Verify" and
  "Download again".
- **Runs**: the default preset (or "by graphics card"), repeats, zones, order and warm lap. Under "Advanced" there:
  the input method, the flight hook, and **runner rights**: "Standard rights" (the default) or "The app's rights".
  This matters only when rbench itself runs as administrator: then the default still starts runners with standard
  rights, so that results match a normal PC.
- **Updates**: "Check for rbench updates once a day (never during a run)" and "Check now"; the same switch covers the
  runner update checks. rbench checks when it starts. "Check now", and "Check for updates" on the Runners tab, look with
  the switch off too. While its releases are not code-signed, rbench only says that there is a new version, with a link
  to the release page: you download and check the installer yourself. Your runs, runners and settings are kept when you
  install over the old version.
- **Privacy and logs**: no telemetry; "Open logs" (`app.log`, `api.log`; the capture helper's `broker.log` is under
  `%ProgramData%\rbench\logs`); "Copy" diagnostics (versions and checks, without paths or names).

## About

rbench's version and licence (GPL-3.0-or-later), the link to the source code, the table of third-party components in
this installation (from the install's own record), the note on the hook pack's source zip, and "Show licence",
"Third-party notices" and "Copy diagnostics".

## Your data

This is `%LOCALAPPDATA%\rbench`. When you chose a data folder (Setup, step 1), `runs\` and `library\` lie there
instead, and `snapshots\` and `play\` when step 1 placed them there; the runs or the library may also lie where you
moved them in Settings. Settings, Folders, shows where each of them is.

```
settings.json                    your settings (rbench-settings-1)
advanced-page.json               your settings of the Advanced page (rbench-advanced-page-1)
save-folders.json                the folders where rbench found saves of the game, and those you chose; safe to delete
runs\<time>-<runner>-<preset>\   one folder per run
jobs\<job>\                      job.json and events.jsonl of each job
library\                         library.json; runners\<id>\ with builds\, hosts\, cache\, source\, target\, logs\;
                                 runtimes\; downloads\
snapshots\saves\, profiles\      the copies of your save and your title profile; play\ for "Play once" folders
presets\                         presets made from your own settings
play\_shared\                    the main save of all runners and the earlier ones, one folder for each: the save
                                 (data\) and its backups (backups\); main.json names the one in use. apart\ is
                                 there only when rbench found settings beside a save and did not know whose they are
play\<runner>\                   the runner's own settings and, when it has one, its own save (data\), with its
                                 backups (backups\)
play\<runner>\launcher\          the runner's own launcher, when rbench took one from a release
vendor\vise\                     only after you downloaded VISE
vendor\virage\                   only after "rbench-cli virage install": VIrage's flight file and its licence texts
cache\github\                    cached GitHub answers
cache\advanced\                  what the Advanced page worked out from your runs; safe to delete, at most about 300 MB
logs\                            app.log, api.log (each up to 2 MB, with 5 older files), crash.log
WebView2\                        the window's browser data
LIVE-RUN.lock, LIVE-JOB.lock     while a run or a job is live; LIVE-RUN.stop while a stop is asked
```

A run folder holds `run.json` (what was run, with every condition), `report.md`, `results.json` (the figures),
`checks.json`, `harness.log` (rbench's own lines with seconds since the start), `runner.log`,
`presentmon-frames.csv`, `scenario.jsonl` (the plugin's events), `memory.jsonl` (new runs: the game's memory at every
reading of the measured lap), the camera files of each pass, the hook's log in `shvi\`, `screenshots\` when the run
took any, and `data\`: the game's data folder of that run (made from your snapshots).

A run that started a new game ([Flying without a save](#flying-without-a-save)) has no `shvi\` folder. It holds
`virage\virage.dll` (the run's own copy of VIrage's flight file), `virage-loaded.txt` (written by the flight file:
how it was started) and `proxy.log` (rbench's proxy: which file it loaded), and its `runner.log` has the flight
file's own lines, marked `virage:`. Its `data\` folder holds no save.

## The game must be on a screen

PresentMon records the frames that are presented; when no frame is shown on any screen it records nothing. This
happens on a laptop whose lid is closed with no other screen active, and when Windows has switched the display off.
A closed laptop also cools differently from an open one, which changes how long the graphics card and the processor
hold their clocks. So, for every run:

- keep the laptop's lid open (or a screen connected and active) and the display on, and do not close the lid during
  a run; setting the lid action to "do nothing" is not enough;
- keep the lid the same for every run you want to compare.

rbench looks whether frames arrive before the first flight. When none has, it writes what Windows says about the game's
window to `harness.log`, puts the window above the others, and minimises it and shows it again if that did not help. A
flight whose first 20 seconds bring no frame ends the run, so that the rest of the route is not flown for nothing.

The game must also be the window in front while a run flies. rbench asks Windows for that when the game's window
appears, and once more before the first flight when the game has lost the front by then. A run whose game was not in
front gets a warning, and `harness.log` says what was: a program (the name of its file), the desktop, or no window.

rbench reads the lid, the console display and the active screens before a run and at its end. A run is refused (the
preflight fails) when the lid is closed and no other screen is active, or when the display is off; it warns when the
lid is closed with an external screen active, when the screens cannot be read with the lid closed, or when the display
is dimmed. A desktop PC has no lid and is judged by its display alone. Every run records the state at its start and
end; a run whose frames could not be seen is invalid (check `run.display`), a run whose lid was opened or closed
during the run gets a warning, and the lid is a blocking condition in comparisons.

## Troubleshooting

**"The data folder cannot be used" / a run is refused with a work-folder check.** The message names the folder and the
rule (a letter that is not plain ASCII, a space, too long). Setup, step 1, offers a folder that works, such as
`C:\rbench-data`, with one press and takes along what you have already.

**The capture test fails, or "the capture needs an elevated console or the installed rbench".** Answer Yes to the
administrator prompt ("Test capture" again). In Settings, Frame capture, "Clean up" ends a capture session an earlier
run or a crash left behind. From a source checkout or a console you started yourself, the capture helper refuses to
work for anything but the installed launchers: start that console as administrator (backend Direct). If the capture
works with "Run as administrator" but not with the helper on your PC, choose backend Direct and start rbench as
administrator, and please report it.

**The hook or the plugin did not load.** In Settings, press "Verify" beside "Hook pack": it names any file that
differs. Check that the runner build passed detection (Runners). An antivirus program may have removed or blocked
`shvi_core.dll`, the plugin or rbench's `xinput1_4.dll`: restore them, or reinstall rbench. The run's `harness.log`
and `shvi\shvi.log` say how far the hook came.

**The flight check or a run never reaches the world, or the camera is off the route.** The save is probably not in
free roam: load it in the game yourself. A save that starts in a mission, a cut-scene or inside a building moves the
character or blocks the flight; make a new manual save in free roam (Setup, step 7, "Play once to make a save").

**The game shows its terms or brightness screen during a run.** The title profile is missing or from another game
version: take a new one in Setup, step 6.

**A run is invalid.** Its page lists the failed checks in plain words. The most common: `clean.pipelines` (the runner
made pipelines during the measured flight: use the warm lap, or run again if it was on), `camera.*` (a hitch or a moved
character: see the save above), `run.display` (see [The game must be on a screen](#the-game-must-be-on-a-screen)),
`run.power` (the PC ran on battery).

**No frames were recorded.** See [The game must be on a screen](#the-game-must-be-on-a-screen).

**"rbench shows its window with the Microsoft Edge WebView2 Runtime, which this PC does not have".** Yes opens
Microsoft's WebView2 page (its Evergreen Standalone Installer works offline); No opens rbench in your web browser
(`rbench.exe --browser`; keep the small rbench window open while you use it).

**A page in your browser says "rbench does not answer" or "rbench does not know this page any more".** The page was
left open after rbench was closed. Close it and use the page that rbench opened when it was started again; "Open in
browser again" in the small rbench window opens another one. If rbench was only away for a while (the PC slept), the
page goes on by itself. When rbench answers the old page again, the page loads itself anew. It does not do that while
a dialog is open or when you have filled something in, because that would be lost: it then says "rbench was started
again", and "Load this page again" does it.

**A runner opens a box of its own at its first start**, for example about an NVIDIA setting (a "shader heap" of some
size) that it needs. The box comes from the runner, not from rbench: read it and answer it there.

- *The box asks for an NVIDIA setting.* "Apply NVIDIA profile" sets it, best before the first start: rbench offers it
  when you add the runner, and it is below the build under "Builds" on the runner's card (Runners). When the box is
  open and its own button does not work, quit the runner, press "Apply NVIDIA profile" and start the runner again.
- *That did not help, the box's own button does not work, and the box names a command.* Quit the runner and run the
  command yourself: on the runner's card press "Open folder", open `hosts` and in it the folder of the build, where the
  runner's program is, type `cmd` in the address bar of that window, press Enter, and type the command as the box
  writes it. If it says that it needs administrator rights, do the same in a Command Prompt that you opened with "Run
  as administrator". Then start the runner again.

In a benchmark nobody answers such a box: the run ends when the runner has written nothing to its log for a minute.
Press "Play once" under "More" on the runner's card, answer the box there, quit the game, and fly again.

**"Open launcher" does nothing.** The launcher may be open already: look in the taskbar, also at its end beside the
clock. Many launchers need Microsoft's WebView2 Runtime and may show nothing without it: install it from Microsoft's
WebView2 page.

**A download breaks off.** When the connection is gone for a moment, rbench goes on with the download by itself, up to
five times, with a pause of 2 to 30 seconds before each, and says so in the box; Cancel works in the pause too. It goes
on where it stopped when the server says that the file is still the same, else from the beginning. If you close rbench
while a runner or a new rbench is downloaded, what is left of it is removed at the next start.

**A download fails.** The message says why: no connection, a host outside the allowed list, a size or hash mismatch
(the file is deleted), or GitHub's limit of 60 requests an hour without an account (the message says when it resets).
Another site may have limits of its own, also on what a project's visitors download in a month: try again later, or look
whether the project names another place for its files.
The reason is also in `app.log` (Settings, "Open logs"), as it is for everything else with a progress box that fails.

**A source build fails.** See the plain-words reason and the log in the runner's `logs\` folder; nothing was added. What
the build left is listed at the end of the Runners tab ("Left over from builds"), where you can remove it. Do that too
when each new try ends at once with "Updating the source failed" or "Checking out the commit failed", which can happen
after a Cancel: the next try then downloads the source anew.

**"The program asks for version ... of the Direct3D 12 runtime".** A runner works only with the version it was made for,
and rbench has or can download only 1.620.2 and 1.621.0. Add a release that holds the program with its `D3D12` folder
("Download release"). If there is none, set the runner up with its own launcher or installer, then add its program from
that folder with "Pick program": rbench uses the `D3D12` folder that lies beside the program there.

**"Nothing was added: the program needs version 621 of Microsoft's Direct3D 12 runtime, and rbench could not download
it".** Check that this PC reaches `api.nuget.org`, then add the runner again. When the details say "No space left on
device", the drive with rbench's library is full: make room there first. A file that is not exactly the one that rbench
knows is never used.

**"This runner loads its controller file too late for rbench's flight".** rbench's flight gets into a runner through
the game-controller library that the runner loads when it starts. This runner loads that library later, or takes its
controllers another way, so rbench cannot fly it on the camera route, whichever way you add it (program, release or
source). You can still measure it: start the game yourself and record a
[timed run](#timed-run-any-runner-played-by-hand) on the Run tab. What follows "Details:" in the message is the
technical reason; copy it when you report the problem.

**rbench was ended during a run** (Task Manager, a crash). The runner ends with it (job object) and the capture helper
stops its capture when it sees rbench gone. The next run marks the unfinished run aborted and removes its stale lock;
from a console, `rbench-cli stop` does the same at once and ends what is left of rbench's own processes.

**SmartScreen or an antivirus program warns.** Compare the installer's SHA-256 with `SHA256SUMS.txt` on the release
page. rbench embeds Python, ships a controller proxy DLL and a hook DLL that loads into the runner's process; such
patterns trigger heuristics. Report a false positive to your antivirus vendor.

**A run with `--provider virage` is refused or fails.** [Flying without a save](#flying-without-a-save) lists the
messages and what to do. VIrage's flight file is loaded into the runner and changes the game in its memory, which a
protection program may not allow. Leave your protection on. When it blocks or removes the file, fly from the
benchmark save: those flights do not use the file.

## Command line

`rbench-cli.exe` (install folder) and `python -I bench.py` (a source checkout) take the same commands:

```
rbench-cli [--config FILE] [--fake] <command> ...
```

Windows does not find the installed `rbench-cli` by its name alone. Open PowerShell and type this line first, in every
new PowerShell window; then the commands work as written here, in any folder:

```
Set-Alias rbench-cli "C:\Program Files\rbench\rbench-cli.exe"
```

| Command | What it does |
| --- | --- |
| `doctor` | the state of everything a run needs; changes nothing |
| `setup [--force]` | verify the hook pack and runtimes, build the proxy (source checkout), prepare the hosts of the runners |
| `runners` | the runners a run may name, with profile and default build |
| `inspect <program>` | whether rbench can fly a runner's program; it reads the file and starts nothing |
| `timed [<program>] [--scene TEXT] [--seconds 60] [--countdown 10] [--label TEXT] [--lab dlss\|fsr\|xess\|game]` | a timed run of a game that is already running (`timed` alone lists the programs with a window) |
| `run <runner> [options]` | one benchmark run |
| `job <file> [--plan]` | several runs as one job; `--plan` prints the order, the preflight and the estimate only |
| `play <runner> [--build KEY] [--purpose profile\|save] [--data-dir FOLDER]` | Play once; `--data-dir` continues in the folder of an earlier one |
| `summarize <run folder or run id>` | analyse, check and report a run again |
| `compare [<run folder> ...] [--latest] [--preset a] [--out FILE]` | a comparison in Markdown; `--latest` takes the newest complete run of each runner for the preset (runs that started a new game only when none flew from the save) |
| `list` | the runs, newest first, with status, mean of zones and verdict |
| `stop` | from a second console: ask the live run to stop, wait for it, then end what is left of rbench's own processes |
| `virage status`, `virage install`, `virage check` | VIrage's flight file, which only `run --provider virage` needs: is it downloaded and unchanged; download it and check it; let Windows load it once in a test program (no game is started). See [Flying without a save](#flying-without-a-save) |

Options of `run`:

| Option | Meaning |
| --- | --- |
| `--build KEY` | the build (default: the runner's default build) |
| `--preset NAME` | `a` (default), `a-taa1`, `b` |
| `--zones 1,2` or `--zones all` | the zones to fly (default: all) |
| `--weather overcast`, `fog` or `rain` | fly in this weather instead of the route's own (sunny) |
| `--screenshots` | three pictures of every zone in the warm lap (needs `--warm`) |
| `--streamline runner` or `--streamline always` | NVIDIA's Streamline layer as the runner does it (the default), or at every start where the runner has a switch for it |
| `--warm` | fly the zones twice and measure the second lap |
| `--provider shvi`, `vise` or `virage` | how the flight gets into the game. `shvi` (the default, the hook pack) and `vise` fly from the benchmark save. `virage` starts a new game without a save: see [Flying without a save](#flying-without-a-save) |
| `--input keys`, `script` or `none` | how buttons are pressed (default: `keys` for `shvi`, `script` for `vise`, `none` for `virage`, which presses nothing) |
| `--label TEXT` | free text stored with the run |
| `--settings-xml FILE` | an experiment: puts this file into the run's data folder as the game's own `settings.xml` |
| `--dry-run` | prepare the run folder and print the command line and environment; start nothing |

Exit codes of `run`: 0 complete, 1 failed, 2 wrong arguments, 3 incomplete (some passes finished), 4 refused before
anything was started, 5 aborted (stopped, or another runner was started).

A job file (`rbench-job-1`); keys left out take the defaults of your settings:

```json
{"schema": "rbench-job-1",
 "runs": [{"runner": "my-runner", "build": null}, {"runner": "other-runner", "build": null}],
 "preset": "a", "zones": "all", "repeats": 3, "warm": true, "order": "interleaved",
 "provider": "shvi", "input": "keys", "label": "after driver update"}
```

It also takes `"weather"` (`overcast`, `fog` or `rain`), `"screenshots": true`, `"streamline": "always"`, and
`"settings_from"` with a runner in place of `"preset"` (your own settings, as on the Run page).

A script can start several jobs one after the other: a job waits up to 10 seconds for the runner of the last one to be
gone.

A job flies from the benchmark save: its `provider` is `shvi` or `vise` and its `input` is `keys` or `script`. A job
that names `virage` or `none` is refused for now; they are for `run` only.

The console shows one line per stage with the seconds since the start; the same lines go to the run's `harness.log`.
Ctrl+C stops a run in order (a second Ctrl+C cuts the waits short). The installed `rbench-cli` uses the capture
helper like the window; from a source checkout the capture needs a console started as administrator.

**Fake mode.** `--fake` runs everything with a stand-in runner and synthetic frames: no game, no runner, nothing
elevated. A fake run is quick and measures nothing; its checks warn that the frames are synthetic.
`python -I tools/dev_server.py --fake --demo --open` serves the window's page to your browser in fake mode, with
constructed demo runs, over a temporary data folder.

### Flying without a save

This is new, a first version, and only the command line offers it. A flight normally starts from your benchmark save.
With `--provider virage` the game starts a new game and needs no save. The results are ranked apart: never with
flights from a save. The flight is then made by a file of the VIrage project, VIrage's flight file (`virage.dll`,
GPL-3.0-or-later), which rbench loads into the runner. The flight file and rbench's proxy have flown this start in
one trial, started by hand, with two runners, on one PC that has no antivirus program. The command below has not
flown a game yet. Nothing more is proven. The benchmark save stays the default and the recommended way for now.

You need what every run needs (the game file, the frame capture, a runner), but no benchmark save. A title profile is
used when you have one; without it the run goes on with a warning. This start reaches no more runners than a flight
from a save does, because the flight file gets into the runner the same way. It may reach fewer: a runner that
loads the game-controller library late can load the file too late.

**1. Download the flight file.** Open PowerShell and type the line with `Set-Alias` from [Command line](#command-line).
Then, once:

```
rbench-cli virage install
```

rbench names the file's licence, downloads VIrage's release 0.7.3 from VIrage's page on GitHub, checks it against the
SHA-256 rbench was built with, and keeps the flight file, its licence texts, the release's README and the release's
own list of its files in `vendor\virage\` of your data folder. It keeps nothing else of the release and starts
nothing. Later, `rbench-cli virage status` says whether the file is still there and unchanged.

**2. If you like, ask whether Windows lets the file load.**

```
rbench-cli virage check
```

This starts no game. It loads the file once in a small test program and says what Windows answered. When a
protection program on your PC blocks or removes the file, the answer says so. Leave your protection on: flights from
the benchmark save are not affected. A good answer does not show that a flight will work. Only a flight shows that.

**3. Fly.** For a first try, zone 1 alone:

```
rbench-cli run <runner> --provider virage --zones 1
```

`rbench-cli runners` lists the names you can put for `<runner>`. Leave `--input` out: nothing is pressed in such a
run. The other options of `run` are accepted with it, but the warm lap, another weather and screenshots have not
been shown to work with this start yet.

What happens: rbench checks the flight file and the game file, puts a checked copy of the flight file into the run
folder and starts the runner. The game starts a new game by itself, without its start screens and without its own
on-screen display, and writes no save. rbench presses nothing, and you should not touch the keyboard, the mouse or a
controller either. Then the zones are flown, recorded and checked as in every run. In the trial all six zones took
about 10 minutes with a filled shader cache. The run appears in Results and in `rbench-cli list` like any other; its
conditions show the save as "none (new game)" and the hook as "virage" with the file's version and the first digits
of its hash. [Your data](#your-data) says which files such a run folder holds.

**When rbench refuses the run**, nothing was started, and the last lines say why:

- "VIrage's flight file is not downloaded yet": do step 1.
- The flight file "is gone or was changed": something on this PC changed or removed it, for example an antivirus
  program. Download it again with step 1. If it happens again, fly from the benchmark save.
- "no game file is chosen" or "the game file cannot be used": pick the game's program again in Setup, step 2. The
  flight file knows one version of the game only.
- "provider virage starts a new game and presses no button": leave `--input` out.

**When rbench stops the run while it prepares it**, the game was not started either. The run's report (`report.md`
in the run folder) then says "rbench could not prepare the run", followed by the reason and what to do: for example
that the run's copy of the flight file was changed, or that a save lay in the run's data folder, where a new game
must find none.

**When the game starts and the run fails before the first flight**, the run's report (`report.md` in the run
folder) says one of these, followed by what was found:

- "VIrage's flight file was not loaded into the runner, or did not start there";
- "VIrage's flight file stopped before the flight": the file itself said that it cannot go on, for example because
  the game in the runner is not the version it knows;
- "VIrage's flight file was loaded, but it did not change the game in time".

In each of the three the flight file could not do its work in this run. The sentence that follows says what to do:
run again where it says so, otherwise fly the runner from the benchmark save (leave `--provider` out).

**Comparing.** A run that started a new game is not the same flight as a run from a save, and rbench never ranks
the two together ([Compare](#compare)). Home's "Latest comparison", Compare with no run ticked and
`rbench-cli compare --latest` keep taking the flights from the save as long as there is one they can take; runs
that started a new game are taken only when there is none. To compare such runs, tick them on Compare, or name
their run folders after `rbench-cli compare`. The window, a job and the saved settings do not offer this start yet.

## Portable data folder and environment variables

| Variable | Effect |
| --- | --- |
| `RBENCH_DATA_ROOT` | the data folder instead of `%LOCALAPPDATA%\rbench` (a portable or test setup), for example `D:\data\rbench`; the path rules apply |
| `RBENCH_CONFIG` | a settings file for `rbench-cli` instead of the data folder's `settings.json` (as `--config`) |
| `RBENCH_HOOK_PACK` | another hook pack folder (a source checkout uses `hookpack\` beside the package) |
| `RBENCH_REAL_DATA` | for developers: folders with real data that opt-in tests may read (see CONTRIBUTING.md) |
