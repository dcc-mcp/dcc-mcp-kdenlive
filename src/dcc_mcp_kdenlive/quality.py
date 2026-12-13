"""Read-only render-output quality checks driven by FFprobe/FFmpeg."""

import json
import math
import re
from pathlib import Path

from .runtime import executable, run_native

# Broadcast-style defaults. Every value is overridable through ``thresholds``.
DEFAULT_THRESHOLDS = {
    "loudness_target_lufs": -23.0,
    "loudness_tolerance_lu": 3.0,
    "silence_lufs": -60.0,
    "clipping_warn_dbfs": -1.0,
    "clipping_fail_dbfs": 0.0,
    "sync_warn_sec": 0.05,
    "sync_fail_sec": 0.2,
    "duration_warn_sec": 0.5,
    "duration_fail_sec": 2.0,
    "black_min_duration_sec": 1.0,
    "black_fail_ratio": 0.5,
    "freeze_min_duration_sec": 1.0,
    "freeze_fail_ratio": 0.5,
}

# Inclusive numeric bounds keep hostile inputs from steering native commands.
THRESHOLD_RANGES = {
    "loudness_target_lufs": (-70.0, 0.0),
    "loudness_tolerance_lu": (0.0, 50.0),
    "silence_lufs": (-70.0, 0.0),
    "clipping_warn_dbfs": (-60.0, 0.0),
    "clipping_fail_dbfs": (-6.0, 6.0),
    "sync_warn_sec": (0.0, 10.0),
    "sync_fail_sec": (0.0, 60.0),
    "duration_warn_sec": (0.0, 60.0),
    "duration_fail_sec": (0.0, 600.0),
    "black_min_duration_sec": (0.0, 3600.0),
    "black_fail_ratio": (0.0, 1.0),
    "freeze_min_duration_sec": (0.0, 3600.0),
    "freeze_fail_ratio": (0.0, 1.0),
}

_STATUS_ORDER = {"pass": 0, "warn": 1, "fail": 2}


def _safe_float(value):
    if value is None or value in ("N/A", ""):
        return None
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    if math.isnan(result) or math.isinf(result):
        return None
    return result


def _number(text):
    """Parse a filter number; non-finite values become JSON null."""
    value = _safe_float(text)
    return None if value is None else round(value, 2)


def _round(value, digits):
    return round(float(value), digits)


def _worst(statuses):
    return max(statuses, key=lambda item: _STATUS_ORDER[item])


def _tier(value, warn, fail):
    if value <= warn:
        return "pass"
    if value <= fail:
        return "warn"
    return "fail"


def _resolve_thresholds(thresholds):
    if thresholds is None:
        return dict(DEFAULT_THRESHOLDS)
    if not isinstance(thresholds, dict):
        raise ValueError("thresholds must be an object")
    unknown = set(thresholds) - set(DEFAULT_THRESHOLDS)
    if unknown:
        raise ValueError("Unknown quality threshold")
    resolved = dict(DEFAULT_THRESHOLDS)
    for key, value in thresholds.items():
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError("Quality thresholds must be numbers")
        low, high = THRESHOLD_RANGES[key]
        if not low <= float(value) <= high:
            raise ValueError("Quality threshold out of range")
        resolved[key] = float(value)
    # A warn threshold above its fail counterpart would let a value beyond the
    # caller's fail bound still classify as pass, so validate the merged pairs.
    for warn_key, fail_key in (
        ("sync_warn_sec", "sync_fail_sec"),
        ("duration_warn_sec", "duration_fail_sec"),
        ("clipping_warn_dbfs", "clipping_fail_dbfs"),
    ):
        if resolved[warn_key] > resolved[fail_key]:
            raise ValueError("Quality warn threshold must not exceed its fail threshold")
    return resolved


def _native(arguments, timeout, parse_json=False):
    """Run a bounded native command without leaking host paths in errors."""
    try:
        output = run_native(arguments, timeout=timeout)
    except (OSError, RuntimeError, ValueError, TimeoutError):
        raise RuntimeError("Quality analysis backend failed") from None
    if parse_json:
        try:
            return json.loads(output)
        except (TypeError, ValueError):
            raise RuntimeError("Quality analysis backend returned invalid data") from None
    return output


def parse_loudness(stderr):
    """Extract the final EBU R128 integrated loudness and true peak."""
    integrated = None
    peak = None
    for line in stderr.splitlines():
        match = re.match(r"^\s+I:\s*(\S+)\s*LUFS\s*$", line)
        if match:
            integrated = _number(match.group(1))
        match = re.match(r"^\s+Peak:\s*(\S+)\s*dBFS\s*$", line)
        if match:
            peak = _number(match.group(1))
    return {"integrated_lufs": integrated, "true_peak_dbfs": peak}


def parse_intervals(stderr, kind, media_duration=None):
    """Pair filter start/end markers; a trailing start runs to media end."""
    starts = [float(value) for value in re.findall(kind + r"_start:\s*([0-9.eE+-]+)", stderr)]
    ends = [float(value) for value in re.findall(kind + r"_end:\s*([0-9.eE+-]+)", stderr)]
    intervals = []
    for index, start in enumerate(starts):
        end = ends[index] if index < len(ends) else media_duration
        if end is None or end < start:
            continue
        intervals.append(
            {
                "start": _round(start, 3),
                "end": _round(end, 3),
                "duration": _round(end - start, 3),
            }
        )
    return sorted(intervals, key=lambda item: item["start"])


def _streams_check(videos, audios):
    status = "pass" if videos and audios else "warn"
    message = (
        "Video and audio streams are both present"
        if status == "pass"
        else "Expected at least one video and one audio stream"
    )
    return {
        "status": status,
        "video_streams": len(videos),
        "audio_streams": len(audios),
        "message": message,
    }


def _duration_check(videos, audios, format_duration, thresholds):
    video_duration = _safe_float(videos[0].get("duration")) if videos else None
    audio_duration = _safe_float(audios[0].get("duration")) if audios else None
    values = [
        value for value in (format_duration, video_duration, audio_duration) if value is not None
    ]
    spread = round(max(values) - min(values), 3) if len(values) >= 2 else 0.0
    status = _tier(spread, thresholds["duration_warn_sec"], thresholds["duration_fail_sec"])
    return {
        "status": status,
        "format_duration_sec": _round(format_duration, 3) if format_duration is not None else None,
        "video_duration_sec": _round(video_duration, 3) if video_duration is not None else None,
        "audio_duration_sec": _round(audio_duration, 3) if audio_duration is not None else None,
        "spread_sec": spread,
        "message": "Container and stream durations agree"
        if status == "pass"
        else "Duration mismatch",
    }


def _sync_check(videos, audios, thresholds):
    video_start = _safe_float(videos[0].get("start_time")) if videos else None
    audio_start = _safe_float(audios[0].get("start_time")) if audios else None
    if video_start is None or audio_start is None:
        return {
            "status": "warn",
            "video_start_sec": None,
            "audio_start_sec": None,
            "offset_sec": None,
            "message": "Stream start times are unavailable",
        }
    offset = round(abs(video_start - audio_start), 3)
    status = _tier(offset, thresholds["sync_warn_sec"], thresholds["sync_fail_sec"])
    return {
        "status": status,
        "video_start_sec": _round(video_start, 3),
        "audio_start_sec": _round(audio_start, 3),
        "offset_sec": offset,
        "message": "Audio and video start together" if status == "pass" else "A/V start offset",
    }


def _loudness_check(source, audios, thresholds, timeout):
    if not audios:
        return {
            "status": "warn",
            "integrated_lufs": None,
            "true_peak_dbfs": None,
            "message": "No audio stream to analyse",
        }
    output = _native(
        [
            executable("ffmpeg"),
            "-hide_banner",
            "-nostats",
            "-i",
            str(source),
            "-map",
            "0:a:0",
            "-af",
            # framelog=quiet suppresses the periodic per-frame log while keeping
            # the final summary, so long inputs cannot push it past run_native's
            # output cap and be misread as silence.
            "ebur128=peak=true:framelog=quiet",
            "-f",
            "null",
            "-",
        ],
        timeout,
    )
    loudness = parse_loudness(output)
    integrated = loudness["integrated_lufs"]
    peak = loudness["true_peak_dbfs"]
    target = thresholds["loudness_target_lufs"]
    tolerance = thresholds["loudness_tolerance_lu"]
    deviation = round(abs(integrated - target), 2) if integrated is not None else None

    status = "pass"
    messages = []
    if integrated is None or integrated <= thresholds["silence_lufs"]:
        status = "fail"
        messages.append("audio is effectively silent")
    elif deviation > 2 * tolerance:
        status = "fail"
        messages.append("integrated loudness is far from target")
    elif deviation > tolerance:
        status = "warn"
        messages.append("integrated loudness is outside the target window")
    if peak is not None and peak > thresholds["clipping_fail_dbfs"]:
        status = "fail"
        messages.append("clipping detected")
    elif peak is not None and peak > thresholds["clipping_warn_dbfs"]:
        status = _worst([status, "warn"])
        messages.append("true peak is near clipping")

    return {
        "status": status,
        "integrated_lufs": integrated,
        "true_peak_dbfs": peak,
        "target_lufs": target,
        "deviation_lu": deviation,
        "message": "; ".join(messages) if messages else "Loudness and peak are within targets",
    }


def _interval_check(intervals, total_duration, fail_ratio, label):
    covered = round(sum(item["duration"] for item in intervals), 3)
    ratio = round(covered / total_duration, 4) if total_duration else 0.0
    if not intervals:
        status = "pass"
        message = "No " + label + " intervals detected"
    elif ratio >= fail_ratio:
        status = "fail"
        message = label.title() + " covers most of the output"
    else:
        status = "warn"
        message = label.title() + " intervals detected"
    return {
        "status": status,
        "intervals": intervals,
        "covered_sec": covered,
        "covered_ratio": ratio,
        "message": message,
    }


def _visual_check(source, kind, videos, total_duration, thresholds, timeout):
    if not videos:
        return {
            "status": "warn",
            "intervals": [],
            "covered_sec": 0.0,
            "covered_ratio": 0.0,
            "message": "No video stream to analyse",
        }
    if kind == "black":
        minimum = thresholds["black_min_duration_sec"]
        expression = "blackdetect=d={}:pix_th=0.10".format(minimum)
        fail_ratio = thresholds["black_fail_ratio"]
        token = "black"
    else:
        minimum = thresholds["freeze_min_duration_sec"]
        expression = "freezedetect=n=-60dB:d={}".format(minimum)
        fail_ratio = thresholds["freeze_fail_ratio"]
        token = "freeze"
    output = _native(
        [
            executable("ffmpeg"),
            "-hide_banner",
            "-nostats",
            "-i",
            str(source),
            # Analyse exactly the stream used for the interval duration basis.
            "-map",
            "0:v:0",
            "-vf",
            expression,
            "-an",
            "-f",
            "null",
            "-",
        ],
        timeout,
    )
    intervals = parse_intervals(output, token, total_duration)
    return _interval_check(intervals, total_duration, fail_ratio, token)


def verify_render_output(path, thresholds=None, timeout=120):
    """Produce a deterministic, read-only QC report for a rendered media file.

    The input is only read; FFmpeg analysis writes to a null muxer and no output
    file is created, replaced or removed. Each check carries a pass/warn/fail
    verdict and the report's overall status is the worst verdict of its checks.
    """
    if (
        isinstance(timeout, bool)
        or not isinstance(timeout, (int, float))
        or not 0 < timeout <= 86400
    ):
        raise ValueError("Timeout must be in (0, 86400]")
    effective = _resolve_thresholds(thresholds)

    source = Path(path)
    if source.is_symlink() or not source.is_file():
        raise ValueError("Input must be an existing regular media file")
    source = source.resolve(strict=True)

    probe = _native(
        [
            executable("ffprobe"),
            "-v",
            "error",
            "-show_format",
            "-show_streams",
            "-of",
            "json",
            str(source),
        ],
        timeout,
        parse_json=True,
    )
    streams = probe.get("streams") or []
    videos = [stream for stream in streams if stream.get("codec_type") == "video"]
    audios = [stream for stream in streams if stream.get("codec_type") == "audio"]
    fmt = probe.get("format") or {}
    format_duration = _safe_float(fmt.get("duration"))
    video_duration = _safe_float(videos[0].get("duration")) if videos else None
    total_duration = next(
        (
            value
            for value in (
                video_duration,
                format_duration,
                _safe_float(audios[0].get("duration")) if audios else None,
            )
            if value is not None
        ),
        0.0,
    )

    checks = {
        "streams": _streams_check(videos, audios),
        "duration": _duration_check(videos, audios, format_duration, effective),
        "loudness": _loudness_check(source, audios, effective, timeout),
        "sync": _sync_check(videos, audios, effective),
        "black": _visual_check(source, "black", videos, total_duration, effective, timeout),
        "freeze": _visual_check(source, "freeze", videos, total_duration, effective, timeout),
    }
    statuses = [check["status"] for check in checks.values()]
    return {
        "tool": "verify_render_output",
        "path": str(source),
        "status": _worst(statuses),
        "checks": checks,
        "summary": {
            "pass": statuses.count("pass"),
            "warn": statuses.count("warn"),
            "fail": statuses.count("fail"),
        },
        "thresholds": effective,
    }
