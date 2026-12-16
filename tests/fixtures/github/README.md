<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
# GitHub fixtures (WP-E1)

Constructed data in the shape of GitHub's public REST API answers, for `tests/test_github.py`,
`tests/test_fetch.py` and `tests/test_runtimes.py`. Nothing here is a live answer, and the tests never reach the
network.

| File | What it holds |
|---|---|
| `releases-vodka.json`, `releases-kovak.json`, `releases-yotikz.json`, `releases-vodka-rdna.json`, `releases-tequila.json` | `GET /repos/<o>/<r>/releases` answers derived from public answers: the API's fields, release tags, dates, pre-release flags, asset names, sizes, content types and states are kept, because the asset picker is tested on them. Owners, every user object, ids, release names and notes, and all addresses are replaced (`example-owner/<name>`). |
| `repo.json` | a `GET /repos/<o>/<r>` answer of the same kind, with constructed owner, ids, description and counts |
| `releases-constructed.json` | hand-made releases: installer only, ambiguous zips, a bare exe, no assets, other systems, an asset not yet uploaded, a draft, checksum files |
| `answers.json` | error answers (status, headers, body): not found, blocked by a DMCA notice (constructed notice link), primary and secondary rate limits, a server error, and the headers of a good answer |
| `chains.json` | redirect chains as `fetch` follows them, for the D3D12 NuGet package, the DLSS `/raw/` address, a Streamline and a runner release asset, and three that must be refused. `recorded: false`: they are constructed from the facts named in `basis`, not captured from a download; replace them with recorded chains when a download is made with the user's yes (or in CI) |
| `github_fixtures.py` | the loader, a replay transport for `fetch`, and a local server on 127.0.0.1 that answers like GitHub (other packages may use it) |

Digests: the fixtures hold no real SHA-256 values. A digest is written `sha256:{sha256:TEXT}`, and the loader replaces
the token by the SHA-256 of the constructed text `"constructed " + TEXT`.
