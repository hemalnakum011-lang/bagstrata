# Investigate a recording offline

Open the HTML output in a modern browser with JavaScript enabled. The page
loads no remote resources. The HTML embeds topic names, evidence and sampled
numeric fields, which can include positions. Review it before sharing.

![Demo showing the shared interruption and later odometry offset](dashboard.png)

- Pick an incident, click an event mark or select a finding's start time to
  frame its interval. Selecting a start time brings the timeline and the
  first displayed topic for that finding into view. Use the topic
  checkboxes to hide unrelated channels.
  Any selected topic keeps a shared event visible. The incident selector
  controls zoom independently of the findings filter.
- Drag horizontally to pan or use the arrow keys. Zoom with + and − around
  the cursor. Press 0 to reset the view and incident selector. The cursor
  stays at zero for a recording with a single timestamp. It shares time across the
  timeline and selected signal. Offset is recorder minus header in ms.
- Search with / and sort by clicking a column. Export JSON downloads all
  matching preview rows across pages in sort order. Time bounds are exact
  decimal strings in nanoseconds. Zoom alone does not filter exported rows.
- The matrix shows directed nearest-header matches from configured sync
  pairs. Check missing coverage findings before drawing conclusions.
- Distributions count positive consecutive recorder intervals over the
  full selection, independent of zoom. Each nonempty bin spans [d, 2d) ns
  for a power of two d. The corresponding frequency range is
  (1e9/(2d), 1e9/d] Hz. Empty bins are omitted and labels rounded.

## Preview limits

For the Python API, pass the same selected rows a second time with
`html(report, samples)` to enable plots. The report alone cannot recover
individual measurements. Keep the recording unchanged between passes.

The first 64 series retain minimum and maximum values per 600 equal time
buckets. Lines can bridge missing observations and zoom cannot recover
discarded samples. Use raw exports for precise analysis. Histogram counts
are computed before downsampling. The timeline draws up to 180 selected
topics. The synchronization matrix skips grids over 10,000 cells. Findings
are limited to the first 20,000 and navigation to the first 1,000 incidents
computed from that prefix. The final preview incident can therefore end
early. Use the CLI for complete results.

## Browser verification

Install Playwright with `python -m pip install playwright` and provision
Chromium with `python -m playwright install chromium`. To reuse a local
binary, set CHROMIUM to its path instead. From the repository root run
`BROWSER_TEST=1 python -m pytest tests/test_dashboard.py`.
Set DASHBOARD_CAPTURE=1 and create build/ beforehand to refresh the
desktop screenshot and save a mobile preview under build/.
