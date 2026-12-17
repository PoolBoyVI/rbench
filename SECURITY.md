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
- **Downloads and updates**: runner releases, runtimes and VISE are fetched over HTTPS from a fixed list of hosts and
  checked against published or pinned SHA-256 values before use; archives are unpacked with checks against path
  tricks, links and oversized content. A way to make rbench accept or run a file that fails those checks is in
  scope.
- **The window** must load only rbench's own page; navigation elsewhere must be refused.

## By design, not a vulnerability

- "Build from source" runs the chosen project's own build scripts with your rights. rbench shows the commands and
  asks first; it cannot make an untrusted project safe to build. Build only projects you trust.
- A runner you add is a program you chose to run; rbench starts it with standard rights but does not sandbox it.
- Until releases are code-signed, the in-app "Update" only opens the release page; you download and check the
  installer yourself.

## What rbench does to limit risk

- Only PresentMon gets administrator rights, through the capture helper; the window, the engine, the runners and the
  build tools run with standard rights.
- rbench asks before every download and every build, and shows where a file comes from.
- Downloads are refused when a redirect leaves the allowed hosts, or when the size or the hash differs; partial files
  are removed.
- Runner releases: only Windows `.zip` files are used, never installers.
- The window's page has no external address and no inline script, and inserts every value as text.
- No telemetry: rbench sends nothing about you or your runs anywhere.
