<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
## What and why

## How it was tested

- [ ] `python -I tools/run_tests.py` passes (every test file on its own), and the total number of tests did not go down
- [ ] New behaviour has a test; fixture data is constructed, not taken from a run on my PC
- [ ] A change to a check, a figure or the comparison rules updates docs/method.md

## Checks

- [ ] Every commit is signed off (`git commit -s`): I wrote this or have the right to submit it under GPL-3.0-or-later (Developer Certificate of Origin)
- [ ] No game file, save, settings profile, third-party binary, or text taken from a closed product
- [ ] No path, user name, machine name, hardware model or run of my PC (`python -I tests/test_publishable.py --report` shows no hit)
- [ ] New source files start with the SPDX line and the copyright line
- [ ] The engine (`rbench/`) still uses the Python standard library only
