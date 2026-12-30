<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
# Security policy

## Reporting a vulnerability

Please report vulnerabilities **privately**: on this repository's GitHub page, open the Security tab and choose
"Report a vulnerability". Do not open a public issue, discussion or pull request for it.

Say what an attacker can do, under which conditions, and how to reproduce it (a constructed example is best). Leave
out your own paths, user name and machine details. We aim to acknowledge a report within 14 days, and we credit
reporters in the advisory unless you ask us not to.

## Supported versions

Only the latest release gets security fixes. A fix ships as a new release; the advisory names the versions affected.

## What matters most

rbench has a few parts where a mistake would matter more than elsewhere:

- **The capture helper** (`rbench-capture.exe`) runs with administrator rights. It must accept requests only from
  rbench's own launchers in its own install folder, over its own named pipe, and must run nothing but the bundled,
  hash- and signature-checked PresentMon, writing only into its own folder under `%ProgramData%\rbench`. It runs
  code from its install folder, so the setup installs only inside Program Files and gives that folder an access list
  that only administrators may change; a way for a standard user to change anything in it is in scope.
- **The local web server** behind rbench's window listens on `127.0.0.1`. Anything that lets another web page or
  another local user drive it (the one-time secret, the session cookie, the `Host` and `X-Rbench` checks, the content
  security policy) is in scope.
- **Downloads and updates**: runner releases on GitHub, runtimes, VISE and VIrage's flight file are fetched over HTTPS
  from a fixed list of hosts and checked against published or pinned SHA-256 values before use; archives are unpacked
  with checks against path tricks, links and oversized content. A way to make rbench accept or run a file that fails
  those checks is in scope.
- **Runners from other sites** (public sites that run Forgejo or Gitea): rbench does not know these sites and cannot say
  whether what they offer is safe. What it must keep true: it asks only hosts with a public name, over HTTPS; a file is
  downloaded only after you have read the hosts it comes from and agreed, and from no other host; the size that the site
  names is checked, and the SHA-256 when the release has a checksum file.
- **VIrage's flight file** is a program of another project that rbench loads into a runner. It is used by one kind
  of run only: a flight that starts a new game, asked for on the command line with `--provider virage`. What rbench
  must keep true about it:
  - It is downloaded only on your request, never by a run and never in the background. Today the request is the
    command `rbench-cli virage install`. The local web server has the same request (`POST /api/virage/install`),
    guarded like every request to it; the window's page does not use it yet.
  - The downloaded zip, the release's own manifest and each file rbench keeps must agree with the SHA-256 values
    rbench pins. rbench keeps the flight file, its licence texts, the release's README and its manifest, unchanged,
    and nothing else of the release.
  - The kept file lies in your data folder, where your other programs can write. So rbench hashes it again before
    every such run, copies it into the run folder, hashes the copy, and hashes the copy once more as the last thing
    before the runner is started. When one of these does not give the pinned value, the run ends and the game is not
    started. The proxy loads the copy a few seconds after that last hash. rbench cannot rule out a change in those
    seconds; the check after the run hashes the copy again.
  - Only rbench's own controller proxy loads the copy into the runner, by the full path of the run's copy, and calls
    nothing in it. The file then runs inside the runner, with the runner's rights: standard rights unless you
    changed that in Settings.
  - The run folder keeps the evidence: `virage\virage.dll` (the run's copy), `proxy.log` (the proxy's lines: which
    file it loaded), `virage-loaded.txt` (written by the flight file: how it was started), and the flight file's own
    lines in `runner.log`, marked `virage:`. `run.json` records the copy's hash. After the run, the checks hash the
    copy again (`hook.pack`) and read in `proxy.log` that the proxy loaded that copy (`hook.boot`).

  A way to make rbench load another file than the pinned one into a runner, or to load the flight file in a run that
  did not ask for it, is in scope.
- **The window** must load only rbench's own page; navigation elsewhere must be refused.

## By design, not a vulnerability

- "Build from source" runs the chosen project's own build scripts with your rights. rbench shows the commands and
  asks first; it cannot make an untrusted project safe to build. Build only projects you trust.
- A runner you add is a program you chose to run; rbench starts it with standard rights but does not sandbox it. The
  same is true of its launcher: rbench starts it only when you press the button, and does not judge or limit what it
  does.
- VIrage's flight file changes the game inside the runner's memory: that is what it is for. rbench checks that the
  file is the one VIrage published, byte for byte. It does not judge what the file does, and it does not sandbox
  it. Download it only if you trust the VIrage project. A program that already runs with your rights can change
  files in your data folder; rbench's hashes show such a change, they do not prevent it.
- A protection program may block or remove VIrage's flight file, because a file that is loaded into another program
  and changes it looks like what such programs guard against. How they treat it is not known yet: the trial that
  flew this start ran on one PC without an antivirus program. Leave your protection on. Where it blocks the file, a
  flight that starts a new game does not work. Flights from the benchmark save do not use the file and are not
  affected.
- Until releases are code-signed, the in-app "Update" only opens the release page; you download and check the
  installer yourself.

## What rbench does to limit risk

- Only PresentMon gets administrator rights, through the capture helper; the window, the engine, the runners and the
  build tools run with standard rights. The one exception is "Apply NVIDIA profile": when you press it, the runner's own
  command `nvprofile` runs once with administrator rights, after a check that the build's files are still those that
  were added. A launcher may ask Windows for administrator rights itself; rbench gives it none. Only where Windows'
  account control is switched off, every program you start has them, a launcher too.
- rbench asks before every download and every build, and shows where a file comes from.
- Downloads are refused when a redirect leaves the allowed hosts (GitHub's, or for another site those you agreed to),
  or when the size or the hash differs; partial files are removed.
- Runner releases: only Windows `.zip` files are used, and an `.exe` only when it is the launcher you said yes to. What
  rbench recognises as an installer is refused.
- VIrage's flight file is loaded only in a run that asks for it, only after it was checked against the pinned
  value, and never with more rights than the runner has. The test `rbench-cli virage check` loads it with standard
  rights even when rbench itself runs as administrator.
- The window's page has no external address and no inline script, and inserts every value as text.
- No telemetry: rbench sends nothing about you or your runs anywhere.
