SPDX-License-Identifier: GPL-3.0-or-later

What rbench makes of the runs that exist, written down so that a change cannot move them without being seen.
tests/test_report.py computes every file again and compares it exactly (class GoldenComparisons).

  keys.json                    every key field with its value (null: not recorded) for each run of the sets
                               and for the record shapes the test builds
  <set>.json                   the Compare page's data for the set (report.compare_data)
  <set>.md                     the command line's text for the set (report.compare)
  <set>.include-invalid.*      the same with the invalid runs counted in

The sets repeats, spread and single are the folders beside this one. The set mixed and the shapes in keys.json
are built by the test: a vise run, runs without a save hash or a route fingerprint, failed runs, a fake run, a
timed run, old runs, and runs that differ in every caveat field.

These files are written again only when a change of existing rankings is wanted and approved. The comment
above GOLDEN in tests/test_report.py says how. A failing golden test is a finding to report, not a file to
refresh.
