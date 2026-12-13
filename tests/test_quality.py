import json
import os
import subprocess

import pytest

from dcc_mcp_kdenlive.quality import (
    DEFAULT_THRESHOLDS,
    _resolve_thresholds,
    parse_intervals,
    parse_loudness,
    verify_render_output,
)
from dcc_mcp_kdenlive.runtime import executable


class TestParsers:
    def test_parse_loudness_summary(self):
        output = (
            "[Parsed_ebur128_0 @ 0x1] t: 0.5 TARGET:-23 LUFS I: -21.8 LUFS\n"
            "    I:         -21.8 LUFS\n"
            "    Peak:      -17.7 dBFS\n"
        )
        assert parse_loudness(output) == {
            "integrated_lufs": -21.8,
            "true_peak_dbfs": -17.7,
        }

    def test_parse_loudness_non_finite_peak_becomes_null(self):
        output = "    I:         -70.0 LUFS\n    Peak:       -inf dBFS\n"
        assert parse_loudness(output) == {"integrated_lufs": -70.0, "true_peak_dbfs": None}

    def test_parse_intervals_pairs_start_and_end(self):
        stderr = (
            "[Parsed_blackdetect_0] black_start:2 black_end:4 black_duration:2\n"
            "[Parsed_blackdetect_0] black_start:6 black_end:7 black_duration:1\n"
        )
        assert parse_intervals(stderr, "black", 10.0) == [
            {"start": 2.0, "end": 4.0, "duration": 2.0},
            {"start": 6.0, "end": 7.0, "duration": 1.0},
        ]

    def test_parse_intervals_unclosed_start_runs_to_media_end(self):
        stderr = "[Parsed_freezedetect_0] lavfi.freezedetect.freeze_start: 0\n"
        assert parse_intervals(stderr, "freeze", 3.0) == [
            {"start": 0.0, "end": 3.0, "duration": 3.0}
        ]


class TestThresholdValidation:
    def test_unknown_threshold_is_rejected(self):
        with pytest.raises(ValueError):
            verify_render_output(__file__, thresholds={"not_a_threshold": 1})

    def test_out_of_range_threshold_is_rejected(self):
        with pytest.raises(ValueError):
            verify_render_output(__file__, thresholds={"loudness_target_lufs": 100})

    def test_defaults_are_returned_verbatim(self):
        assert _resolve_thresholds(None) == DEFAULT_THRESHOLDS

    @pytest.mark.parametrize(
        "override",
        [
            {"sync_fail_sec": 0.02},
            {"duration_warn_sec": 5, "duration_fail_sec": 2},
            {"clipping_warn_dbfs": 0, "clipping_fail_dbfs": -1},
        ],
    )
    def test_warn_must_not_exceed_fail_after_merge(self, override):
        with pytest.raises(ValueError, match="warn threshold"):
            verify_render_output(__file__, thresholds=override)


def _make_video(path, video_filter, audio_filter):
    subprocess.run(
        [
            executable("ffmpeg"),
            "-hide_banner",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            video_filter,
            "-f",
            "lavfi",
            "-i",
            audio_filter,
            "-map",
            "0:v",
            "-map",
            "1:a",
            "-c:v",
            "mpeg4",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "pcm_s16le",
            "-t",
            "3",
            "-y",
            str(path),
        ],
        check=True,
        timeout=60,
    )


@pytest.mark.live
@pytest.mark.skipif(os.environ.get("KDENLIVE_LIVE_TEST") != "1", reason="Requires installed FFmpeg")
def test_good_render_passes(tmp_path):
    path = tmp_path / "good.mp4"
    _make_video(
        path,
        "testsrc2=s=64x64:r=10:d=3",
        "sine=frequency=1000:sample_rate=48000:d=3",
    )
    before = path.read_bytes()
    report = verify_render_output(str(path))
    assert report["status"] == "pass"
    assert set(report["checks"]) == {
        "streams",
        "duration",
        "loudness",
        "sync",
        "black",
        "freeze",
    }
    assert all(check["status"] == "pass" for check in report["checks"].values())
    assert path.read_bytes() == before, "QC must not modify the input file"
    assert json.loads(json.dumps(report))["status"] == "pass"


@pytest.mark.live
@pytest.mark.skipif(os.environ.get("KDENLIVE_LIVE_TEST") != "1", reason="Requires installed FFmpeg")
def test_black_and_silent_render_fails_with_intervals(tmp_path):
    path = tmp_path / "bad.mp4"
    _make_video(
        path,
        "color=c=black:s=64x64:r=10:d=3",
        "anullsrc=r=48000:cl=mono:d=3",
    )
    before = path.read_bytes()
    report = verify_render_output(str(path))
    assert report["status"] == "fail"
    assert report["checks"]["loudness"]["status"] == "fail"
    assert report["checks"]["black"]["status"] == "fail"
    assert report["checks"]["freeze"]["status"] == "fail"
    black = report["checks"]["black"]["intervals"]
    assert black and any(item["duration"] >= 1.0 for item in black)
    assert path.read_bytes() == before, "QC must not modify the input file"


@pytest.mark.live
@pytest.mark.skipif(os.environ.get("KDENLIVE_LIVE_TEST") != "1", reason="Requires installed FFmpeg")
def test_report_is_repeatable(tmp_path):
    path = tmp_path / "repeat.mp4"
    _make_video(
        path,
        "testsrc2=s=64x64:r=10:d=3",
        "sine=frequency=1000:sample_rate=48000:d=3",
    )
    first = verify_render_output(str(path))
    second = verify_render_output(str(path))
    assert first == second


@pytest.mark.live
@pytest.mark.skipif(os.environ.get("KDENLIVE_LIVE_TEST") != "1", reason="Requires installed FFmpeg")
def test_long_audible_sample_is_not_misread_as_silent(tmp_path):
    # The default ebur128 framelog grows with duration and can push the final
    # summary past run_native's output cap; framelog=quiet keeps it bounded.
    path = tmp_path / "long.mp4"
    subprocess.run(
        [
            executable("ffmpeg"),
            "-hide_banner",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            "color=c=red:s=64x64:r=5:d=120",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=1000:sample_rate=8000:d=120",
            "-map",
            "0:v",
            "-map",
            "1:a",
            "-c:v",
            "mpeg4",
            "-c:a",
            "pcm_s16le",
            "-t",
            "120",
            "-y",
            str(path),
        ],
        check=True,
        timeout=120,
    )
    report = verify_render_output(str(path))
    loudness = report["checks"]["loudness"]
    assert loudness["integrated_lufs"] is not None
    assert loudness["status"] != "fail"
    assert "silent" not in loudness["message"]
