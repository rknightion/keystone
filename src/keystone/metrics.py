"""Prometheus text exposition of Keystone's status, served at ``/metrics`` on the status UI.

Every value comes from the same status snapshot as ``/api/status``, so the two never disagree.
No client library is needed: the format is plain text (Prometheus exposition format 0.0.4).
Counters are process-lifetime totals and reset when Keystone restarts, which Prometheus's
``rate()`` and ``increase()`` already handle.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping
from typing import Any

CONTENT_TYPE = "text/plain; version=0.0.4; charset=utf-8"

Labels = Mapping[str, str]
Sample = tuple[Labels, Any]


def _escape(value: str) -> str:
    return value.replace("\\", "\\\\").replace("\n", "\\n").replace('"', '\\"')


def _number(value: Any) -> float | None:
    if isinstance(value, bool):
        return 1.0 if value else 0.0
    if isinstance(value, int | float) and math.isfinite(value):
        return float(value)
    return None


def _format(value: float) -> str:
    return str(int(value)) if value.is_integer() else repr(value)


class _Exposition:
    def __init__(self) -> None:
        self._lines: list[str] = []

    def family(self, name: str, kind: str, help_text: str, samples: Iterable[Sample]) -> None:
        rows = []
        for labels, raw in samples:
            value = _number(raw)
            if value is None:
                continue
            label_text = ",".join(f'{k}="{_escape(str(v))}"' for k, v in labels.items())
            rows.append(f"{name}{{{label_text}}} {_format(value)}" if label_text else f"{name} {_format(value)}")
        if not rows:
            return
        self._lines += [f"# HELP {name} {help_text}", f"# TYPE {name} {kind}", *rows]

    def gauge(self, name: str, help_text: str, value: Any, labels: Labels | None = None) -> None:
        self.family(name, "gauge", help_text, [(labels or {}, value)])

    def counter(self, name: str, help_text: str, value: Any, labels: Labels | None = None) -> None:
        self.family(name, "counter", help_text, [(labels or {}, value)])

    def summary(self, name: str, help_text: str, total: Any, count: Any) -> None:
        total, count = _number(total), _number(count)
        if total is None or count is None:
            return
        self._lines += [
            f"# HELP {name} {help_text}",
            f"# TYPE {name} summary",
            f"{name}_sum {_format(total)}",
            f"{name}_count {_format(count)}",
        ]

    def text(self) -> str:
        return "\n".join(self._lines) + "\n"


def _ms_to_seconds(value: Any) -> float | None:
    number = _number(value)
    return None if number is None else number / 1000.0


def render_metrics(status: Mapping[str, Any]) -> str:
    """Render a ``/api/status`` snapshot as Prometheus text."""
    out = _Exposition()
    sub = lambda key: status.get(key) or {}  # noqa: E731

    out.gauge(
        "keystone_build_info",
        "Keystone version; always 1.",
        1,
        {"version": str(status.get("version") or "")},
    )

    control = sub("control")
    out.gauge("keystone_adopted", "1 when Protect has adopted this AI Key.", control.get("adopted"))
    out.gauge(
        "keystone_controller_connected",
        "1 while the control channel to Protect is connected.",
        control.get("connected"),
    )
    out.counter(
        "keystone_controller_connections_total",
        "Control-channel connections made to Protect.",
        control.get("connections"),
    )
    out.family(
        "keystone_controller_commands_total",
        "counter",
        "Control commands received from Protect, by command.",
        [({"command": str(cmd)}, count) for cmd, count in sorted((control.get("commands") or {}).items())],
    )

    discovery = sub("discovery")
    out.counter(
        "keystone_discovery_datagrams_received_total",
        "UDP 10001 discovery datagrams received.",
        discovery.get("datagramsReceived"),
    )
    out.counter(
        "keystone_discovery_replies_total",
        "UDP 10001 discovery replies attempted.",
        discovery.get("replyAttempts"),
    )
    out.counter(
        "keystone_discovery_socket_errors_total",
        "UDP 10001 discovery socket errors.",
        discovery.get("socketErrors"),
    )

    search = sub("search")
    out.gauge(
        "keystone_search_connected",
        "1 while Protect's Find Anything channel is connected.",
        search.get("connected"),
    )
    out.family(
        "keystone_search_queries_total",
        "counter",
        "Find Anything queries served, by kind.",
        [
            ({"kind": "text"}, search.get("queriesServed")),
            ({"kind": "image"}, search.get("imageQueriesServed")),
        ],
    )
    out.gauge(
        "keystone_search_semantic_index_ready",
        "1 when the semantic tag index is built.",
        (search.get("semanticIndex") or {}).get("ready"),
    )

    worker = sub("worker")
    out.family(
        "keystone_jobs_queued",
        "gauge",
        "Jobs waiting, by queue.",
        [
            ({"queue": "live"}, worker.get("liveQueued")),
            ({"queue": "retroactive"}, worker.get("retroactiveQueued")),
            ({"queue": "stt"}, worker.get("sttQueued")),
        ],
    )
    out.family(
        "keystone_jobs_active",
        "gauge",
        "Jobs running, by queue.",
        [
            ({"queue": "live"}, worker.get("liveActive")),
            ({"queue": "retroactive"}, worker.get("retroactiveActive")),
            ({"queue": "stt"}, worker.get("sttActive")),
        ],
    )
    out.family(
        "keystone_jobs_total",
        "counter",
        "Jobs finished, by kind and result.",
        [
            ({"kind": "all", "result": "completed"}, worker.get("completed")),
            ({"kind": "all", "result": "failed"}, worker.get("failed")),
            ({"kind": "retroactive", "result": "completed"}, worker.get("retroactiveCompleted")),
            ({"kind": "retroactive", "result": "failed"}, worker.get("retroactiveFailed")),
            ({"kind": "stt", "result": "completed"}, worker.get("sttCompleted")),
            ({"kind": "stt", "result": "failed"}, worker.get("sttFailed")),
            ({"kind": "enhance", "result": "completed"}, worker.get("enhanceCompleted")),
            ({"kind": "enhance", "result": "failed"}, worker.get("enhanceFailed")),
        ],
    )
    out.family(
        "keystone_retroactive_images_total",
        "counter",
        "Images handled by retroactive backfill, by result.",
        [
            ({"result": "indexed"}, worker.get("retroactiveImagesIndexed")),
            ({"result": "skipped"}, worker.get("retroactiveImagesSkipped")),
        ],
    )
    out.summary(
        "keystone_caption_duration_seconds",
        "Time spent producing event captions.",
        _ms_to_seconds(worker.get("captionTotalMs")),
        worker.get("captionCount"),
    )
    out.gauge(
        "keystone_caption_last_duration_seconds",
        "Duration of the most recent event caption.",
        _ms_to_seconds(worker.get("lastLatencyMs")),
    )
    out.gauge(
        "keystone_caption_consecutive_failures",
        "Caption jobs failed in a row since the last success.",
        worker.get("captionConsecutiveFailed"),
    )
    out.gauge(
        "keystone_caption_last_success_timestamp_seconds",
        "Unix time of the last successful caption.",
        _ms_to_seconds(worker.get("captionLastSuccessAt")),
    )
    out.gauge(
        "keystone_caption_last_error_timestamp_seconds",
        "Unix time of the last failed caption.",
        _ms_to_seconds(worker.get("captionLastErrorAt")),
    )
    out.counter("keystone_stt_segments_total", "Speech segments transcribed.", worker.get("sttSegments"))
    out.counter("keystone_stt_empty_total", "Speech jobs that found no speech.", worker.get("sttEmpty"))
    out.family(
        "keystone_lpr_total",
        "counter",
        "AI Key licence plate work, by stage.",
        [
            ({"stage": "events"}, worker.get("lprEvents")),
            ({"stage": "plates"}, worker.get("lprPlates")),
            ({"stage": "uploads"}, worker.get("lprUploads")),
        ],
    )

    faces = sub("faces")
    out.counter("keystone_faces_events_scanned_total", "Events scanned for faces.", faces.get("eventsScanned"))
    out.counter("keystone_faces_matched_total", "Faces matched to a known person.", faces.get("facesMatched"))
    out.gauge(
        "keystone_faces_gallery_people",
        "People in the face gallery.",
        (faces.get("gallery") or {}).get("people"),
    )

    out.family(
        "keystone_feature_enabled",
        "gauge",
        "1 when a feature is enabled in config.",
        [({"feature": name}, sub(name).get("enabled")) for name in _FEATURES],
    )
    out.family(
        "keystone_feature_ready",
        "gauge",
        "1 when a feature is loaded and ready.",
        [({"feature": name}, sub(name).get("ready")) for name in _FEATURES],
    )

    inference = sub("inference")
    models = sorted(inference.items())
    out.family(
        "keystone_inference_runs_total",
        "counter",
        "Local model inference runs, by model and execution provider.",
        [({"model": m, "provider": str(h.get("provider") or "")}, h.get("runs")) for m, h in models],
    )
    out.family(
        "keystone_inference_failures_total",
        "counter",
        "Local model inference failures, by model and execution provider.",
        [({"model": m, "provider": str(h.get("provider") or "")}, h.get("failures")) for m, h in models],
    )
    out.family(
        "keystone_inference_fell_back",
        "gauge",
        "1 when a model fell back from its requested execution provider.",
        [({"model": m}, h.get("fellBack")) for m, h in models],
    )

    return out.text()


_FEATURES = ("vision", "faces", "stt", "lpr", "enhance", "embeddings")
