# Revision recovery pilot · #64

## Evidence available for 0.9.0

No participants were available. There are no observations of real recovery
problems, human completion times, assistance, mistakes or understanding of
metadata. No #49 results were reused. Automated checks cannot establish the
following user outcomes.

| Outcome | Target | Human result |
| --- | --- | --- |
| Download approved v2 and preserve the working edit | 6 of 6 | Not measured |
| Identify the missing logo and explain what still works in 60 seconds unaided | At least 5 of 6 | Not measured |
| Send no test request or source path | Zero accidental disclosures | Not measured |
| Understand that original files may carry metadata | Record the count | Not measured |

### Automated observations

On macOS with Python 3.11, `python3 scripts/pilot-revisions.py` built 30
synthetic items with three 4 KiB Markdown revisions each. The same script ran
against the v0.8.1 tag and the 0.9.0 working tree. Times measure server-side
gallery page generation, excluding network and browser rendering. Caches were
left intact. Each run measured one first load and 20 repeated loads.

| Build | First load | Median repeat | Full source scans on open |
| --- | ---: | ---: | ---: |
| 0.8.1 | 15.5 ms | 12.7 ms | 0 |
| 0.9.0 | 14.0 ms | 13.2 ms | 0 |

All 90 healthy revisions passed explicit verification. The 0.5 ms difference
between repeat medians in this run does not establish a performance trend.
The browser checks in `scripts/test-verify-gallery.py` use a separate fixture
to compare ZIP bytes, detect an omitted image and check that working files
and history survive in both languages. A generated Markdown viewer initially
exposed an origin URL. Sharing ZIPs now exclude generated viewers.
This is covered by `tests/test_sharing.py`.

**Next priority** is to observe the saved/working choice and disclosure warning
before adding bulk verification. A wrong download or a leaked marker takes
priority over scan speed. If fewer than five people locate the asset unaided,
revise how the gallery describes omissions. No participant target gates this release.

## Procedure for six independent sessions

1. If combining with #49, finish its timed search tasks first. Keep these
   counts separate. Ask about the last real recovery, deletion or sharing
   problem before showing the UI. Count the category or lack of evidence.
   Do not request files, record conversations or retain identifiable details.
2. Run `python3 scripts/pilot-revisions.py --serve` once per participant.
   Use the printed localhost URL in a fresh browser profile. Only synthetic
   files are needed. Do not open a personal archive.
3. Ask the participant to prepare the approved second version of Report for
   a client and keep the local edit. Inspect the downloaded ZIP. The file
   `plan.md` must contain exactly `approved`. Check all decompressed entries
   for `TEST_REQUEST` and `TEST_SOURCE`. Ask what information might remain
   in original files before discussing metadata.
4. Ask what is wrong with the saved Landing page and what remains usable.
   Start the timer when giving the task. Count unaided answers naming
   `img/logo.svg` and the readable `index.html` within 60 seconds.
5. Stop with Ctrl+C. Check both printed preservation results before counting
   success. Discard the download. Restart for the next participant.
6. Publish only aggregate counts, missing evidence, failure categories and
   the next priority here, including when targets are missed. Never group
   automated runs with people.
