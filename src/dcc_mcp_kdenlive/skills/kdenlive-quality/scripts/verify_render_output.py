"""Read-only render QC that reports duration/stream consistency, loudness and clipping, A/V sync, black and freeze intervals with pass/warn/fail thresholds."""

from dcc_mcp_kdenlive.quality import verify_render_output


def main(**kwargs):
    return verify_render_output(**kwargs)
