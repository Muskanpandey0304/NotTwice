# 0003: A static HTML inspector instead of a Streamlit app

- **Status:** accepted
- **Date:** 2026-12-13

## Context

The plan called for a Streamlit app to inspect runs. Streamlit, Plotly and their dependencies (pandas, NumPy, PyArrow) take several hundred MB, need a running server, and a hosted app goes to sleep when nobody uses it. The inspector only has to show recorded events, which are small.

## Decision

`nottwice inspector` writes one self-contained HTML file: the runs' events are embedded as JSON, and plain JavaScript draws the lane timelines, tooltips and event tables. No server and no packages.

## Consequences

- The page opens from disk and can be hosted on GitHub Pages, so a reviewer always has a working link.
- The JavaScript is hand-written and is not type-checked. A test checks the embedded data.
- A page holds a few hundred runs comfortably; larger result sets are filtered by strategy.
