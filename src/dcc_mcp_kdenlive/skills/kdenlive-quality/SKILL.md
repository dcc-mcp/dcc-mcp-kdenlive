---
name: kdenlive-quality
description: Read-only render QC that reports duration/stream consistency, loudness and clipping, A/V sync, black and freeze intervals with pass/warn/fail thresholds.
compatibility: "Python 3.7+, dcc-mcp-core 0.22.2+, Kdenlive/MLT installed for native operations"
metadata:
  dcc-mcp:
    dcc: kdenlive
    layer: domain
    version: "0.1.0" # x-release-please-version
    tools: tools.yaml
    tags: [kdenlive, video, pipeline]
    search-hint: "Kdenlive quality verify_render_output"
---

# Kdenlive Quality

Discover and describe tools before calls. File edits create new artifacts; inspect the returned file before opening it in the editor. Supply expected_sha256 for revision fencing. Frames are integers; end frames are inclusive. File results are not live editor readback.

Grouped clips, nested sequences, timeline model operations and other editor-only features use the shared ui-control skill on a GUI instance bound to an exact Kdenlive PID and HWND. Report provider=dcc-cua and its runtime version before UI observation. Use snapshot -> act -> snapshot and stop the session when done. Never switch to another UI provider or retry after a policy rejection or user interruption.

For rendering, poll the core job ID until terminal; a timeout is not completion. Cancellation terminates the owned render process and cleans partial output.

`verify_render_output` is strictly read-only. It accepts a rendered media path plus optional numeric thresholds and returns one deterministic JSON report with pass/warn/fail verdicts for stream/duration consistency, integrated loudness and true peak, A/V start offset, black intervals and freeze intervals. Analysis uses FFprobe and FFmpeg with a null muxer; no output file is created, replaced or removed. The overall status is the worst individual verdict. Intervals are reported in seconds; thresholds are inclusive and validated against fixed numeric bounds.
