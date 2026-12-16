"""Synthetic location parsing, provenance and lifecycle regressions."""

from threading import Event

import pytest

from elowen.analysis.geospatial_engine import extract_geospatial_observations
from elowen.application.geospatial_service import GeospatialService
from elowen.domain.contracts import InvestigationContext
from elowen.domain.contracts import OperationResult, OperationState
from elowen.domain.geospatial import GeospatialResult
from elowen.utils.synthetic_geospatial import build_synthetic_geospatial_zip, synthetic_manifest


def _message(message_id="message-1", **values):
    return {"id": message_id, "conversation_id": "conversation-synthetic",
        "source_reference_id": "source-chat", "source_name": "chat.txt",
        "source_sha256": "a" * 64, "line_start": 4, "line_end": 4,
        "text_original": "Ubicación sintética 19.432608, -99.133209",
        "original_timestamp": "08/12/2026, 09:15", "timestamp_local": None,
        "timestamp_quality": "LOCAL_NO_ZONE", "participant_label": "Persona sintética",
        "conversation_title": "Chat sintético", **values}


def _artifact(kind, original, normalized=None, **values):
    return {"id": f"artifact-{kind}", "artifact_type": kind,
        "value_original": original, "value_normalized": normalized,
        "validation_status": "RANGE_VALID_POTENTIAL_COORDINATE",
        "detail_json": "{}", "message_id": "message-1",
        "source_reference_id": "source-chat", "start_offset": 0,
        "end_offset": len(original), **values}


def _extract(artifacts, *, messages=None, media=()):
    return extract_geospatial_observations(case_id=7, evidence_id="evidence-synthetic",
        work_copy_id="copy-synthetic", analysis_id="analysis-synthetic",
        intelligence_run_id="run-synthetic", messages=messages or (_message(),),
        artifacts=artifacts, media=media)


def test_locations_retain_source_context_hashes_and_never_resolve_short_links():
    artifacts = [
        _artifact("COORDINATE_TEXT", "19.432608, -99.133209", "19.43260800,-99.13320900"),
        _artifact("URL_TEXT", "https://www.google.com/maps?q=19.432608,-99.133209"),
        _artifact("URL_TEXT", "https://maps.app.goo.gl/SYNTHETIC-ONLY"),
        _artifact("EXIF_GPS_COORDINATE", '{"latitude":37.8,"longitude":-122.4}',
            "37.80000000,-122.40000000", detail_json='{"attachment_id":"attachment-synthetic"}',
            message_id=None),
    ]
    observations, limited = _extract(artifacts, media=({"attachment_id":"attachment-synthetic",
        "sha256":"b" * 64, "source_sha256":"e" * 64,
        "original_name":"gps_photo.jpg"},))
    assert not limited
    by_type = {item.observation_type: item for item in observations}
    assert set(by_type) == {"COORDINATE_TEXT", "GOOGLE_MAPS_LINK", "EXIF_GPS"}
    assert len(observations) == 4
    assert by_type["COORDINATE_TEXT"].location_status == "SHARED_LOCATION"
    assert next(item for item in observations if "maps?q=" in item.value_original).latitude == 19.432608
    assert next(item for item in observations if "maps.app.goo.gl" in item.value_original).location_status == "UNKNOWN_LOCATION"
    gps = by_type["EXIF_GPS"]
    assert gps.location_status == "DECLARED_METADATA"
    assert gps.attachment_id == "attachment-synthetic" and gps.attachment_sha256 == "b" * 64
    assert gps.message_id is None
    assert gps.source_sha256 == "e" * 64
    textual = by_type["COORDINATE_TEXT"]
    assert textual.participant_label == "Persona sintética"
    assert textual.timestamp_original == "08/12/2026, 09:15"
    assert textual.source_sha256 == "a" * 64 and textual.source_reference_id == "source-chat"
    assert textual.value_original == "19.432608, -99.133209"
    assert textual.message_text == "Ubicación sintética 19.432608, -99.133209"


def test_invalid_coordinate_ranges_and_untrusted_hosts_do_not_create_map_markers():
    artifacts = [
        _artifact("COORDINATE_TEXT", "91.0, 181.0", None,
            validation_status="OUT_OF_RANGE"),
        _artifact("URL_TEXT", "https://evil.example/maps?q=19.4,-99.1"),
        _artifact("URL_TEXT", "https://user@www.google.com/maps?q=19.4,-99.1"),
        _artifact("URL_TEXT", "https://www.google.com:8443/maps?q=19.4,-99.1"),
    ]
    observations, _ = _extract(artifacts)
    assert len(observations) == 1
    assert observations[0].location_status == "UNKNOWN_LOCATION"
    assert observations[0].latitude is observations[0].longitude is None
    assert observations[0].validation_status == "OUT_OF_RANGE"


def test_exif_gps_requires_a_readable_physical_attachment_hash():
    artifact = _artifact("EXIF_GPS_COORDINATE",
        '{"latitude":37.8,"longitude":-122.4}', "37.80000000,-122.40000000",
        detail_json='{"attachment_id":"attachment-synthetic"}', message_id=None)
    observations, _ = _extract((artifact,), media=())
    assert len(observations) == 1
    observation = observations[0]
    assert observation.location_status == "UNKNOWN_LOCATION"
    assert observation.latitude is observation.longitude is None
    assert observation.attachment_id == "attachment-synthetic"
    assert observation.attachment_sha256 is None
    assert observation.validation_status == "INVALID_EXIF_COORDINATES_OR_ATTACHMENT_HASH_MISSING"


def test_geo_uri_and_map_path_coordinates_are_parsed_without_network_access():
    message = _message(text_original=("geo:37.8034,-122.4111 "
        "https://www.google.com/maps/@40.7128,-74.0060,12z"))
    artifacts = [_artifact("URL_TEXT", "https://www.google.com/maps/@40.7128,-74.0060,12z")]
    observations, _ = _extract(artifacts, messages=(message,))
    coordinates = {(item.latitude, item.longitude) for item in observations}
    assert coordinates == {(37.8034, -122.4111), (40.7128, -74.006)}
    assert {item.observation_type for item in observations} == {"GEO_URI", "GOOGLE_MAPS_LINK"}


def test_conversation_and_local_date_scope_excludes_unknown_or_foreign_messages():
    expected = _message()
    expected["timestamp_local"] = "2026-12-08T09:15:00"
    foreign = _message("message-foreign", conversation_id="conversation-other",
        timestamp_local="2026-12-08T10:15:00")
    unknown_date = _message("message-unknown-date", timestamp_local=None)
    artifacts = [_artifact("COORDINATE_TEXT", "19.432608, -99.133209",
        "19.43260800,-99.13320900", message_id="message-1"),
        _artifact("COORDINATE_TEXT", "20.000000, -100.000000",
        "20.00000000,-100.00000000", message_id="message-foreign"),
        _artifact("COORDINATE_TEXT", "21.000000, -101.000000",
        "21.00000000,-101.00000000", message_id="message-unknown-date")]
    observations, _ = extract_geospatial_observations(case_id=7,
        evidence_id="evidence-synthetic", work_copy_id="copy-synthetic",
        analysis_id="analysis-synthetic", intelligence_run_id="run-synthetic",
        messages=(expected, foreign, unknown_date), artifacts=artifacts, media=(),
        conversation_id="conversation-synthetic", period_start="2026-12-08",
        period_end="2026-12-08")
    assert len(observations) == 1
    assert observations[0].message_id == "message-1"


def test_synthetic_geospatial_archive_is_binary_reproducible_and_hash_manifest_matches():
    first = build_synthetic_geospatial_zip()
    second = build_synthetic_geospatial_zip()
    assert first == second
    manifest = synthetic_manifest(first)
    assert manifest["archive_sha256"]
    assert {item["path"] for item in manifest["files"]} == {
        "SYNTHETIC_NOTICE.json", "chat.txt", "gps_photo.jpg"}
    assert all(len(item["sha256"]) == 64 for item in manifest["files"])


def test_geospatial_service_requires_current_verified_context_and_audits_without_source_text():
    context = InvestigationContext(case_id="7", evidence_id="evidence-synthetic",
        work_copy_id="copy-synthetic", analysis_id="analysis-synthetic",
        intelligence_run_id="run-synthetic")
    state = {"context": context}
    audit_events = []
    class _Audit:
        def record_event(self, event, actor, outcome, **kwargs):
            audit_events.append((event, kwargs.get("details", {})))
    service = GeospatialService("unused.db", provenance_verifier=lambda *_args, **_kwargs: {"verified": True},
        context_provider=lambda: state["context"], audit=_Audit())
    service.repository.load_run_inputs = lambda *_args, **_kwargs: {
        "source_sha256":"c" * 64, "result_sha256":"d" * 64,
        "messages":(_message(),), "artifacts":(_artifact("COORDINATE_TEXT",
            "19.432608, -99.133209", "19.43260800,-99.13320900"),), "media":(), "limits":()}
    result = service.inspect_run(context, actor="Synthetic examiner")
    assert result.observations[0].case_id == "7"
    assert "GEOSPATIAL_ANALYSIS_COMPLETED" in {event for event, _ in audit_events}
    assert all("Ubicación sintética" not in str(details) for _, details in audit_events)

    stale = InvestigationContext(case_id="7", evidence_id="other-evidence",
        work_copy_id="other-copy", analysis_id="other-analysis", intelligence_run_id="other-run")
    state["context"] = stale
    with pytest.raises(ValueError, match="context"):
        service.inspect_run(context, actor="Synthetic examiner")


def test_geospatial_service_audits_cooperative_cancellation_without_reading():
    context = InvestigationContext(case_id="7", evidence_id="evidence-synthetic",
        work_copy_id="copy-synthetic", analysis_id="analysis-synthetic",
        intelligence_run_id="run-synthetic")
    events = []
    class _Audit:
        def record_event(self, event, actor, outcome, **_kwargs): events.append(event)
    service = GeospatialService("unused.db", provenance_verifier=lambda *_args, **_kwargs: {"verified": True},
        context_provider=lambda: context, audit=_Audit())
    called = []
    service.repository.load_run_inputs = lambda *_args, **_kwargs: called.append(True)
    cancelled = Event(); cancelled.set()
    with pytest.raises(InterruptedError):
        service.inspect_run(context, actor="Synthetic examiner", cancel_event=cancelled)
    assert called == []
    assert "GEOSPATIAL_ANALYSIS_CANCELLED" in events


def test_geospatial_service_discards_context_changed_during_source_load():
    context = InvestigationContext(case_id="7", evidence_id="evidence-synthetic",
        work_copy_id="copy-synthetic", analysis_id="analysis-synthetic",
        intelligence_run_id="run-synthetic")
    changed = InvestigationContext(case_id="8", evidence_id="other-evidence",
        work_copy_id="other-copy", analysis_id="other-analysis",
        intelligence_run_id="other-run")
    state = {"context": context}
    events = []
    class _Audit:
        def record_event(self, event, *_args, **_kwargs): events.append(event)
    service = GeospatialService("unused.db", provenance_verifier=lambda *_args, **_kwargs: {"verified": True},
        context_provider=lambda: state["context"], audit=_Audit())
    def load(*_args, **_kwargs):
        state["context"] = changed
        return {"source_sha256":"c" * 64, "result_sha256":"d" * 64,
            "messages":(_message(),), "artifacts":(_artifact("COORDINATE_TEXT",
                "19.432608, -99.133209", "19.43260800,-99.13320900"),),
            "media":(), "limits":()}
    service.repository.load_run_inputs = load
    with pytest.raises(ValueError, match="context changed"):
        service.inspect_run(context, actor="Synthetic examiner")
    assert "GEOSPATIAL_ANALYSIS_COMPLETED" not in events
    assert "GEOSPATIAL_ANALYSIS_FAILED" in events


def test_operation_result_publication_compares_the_typed_coordinator_snapshot():
    context = InvestigationContext(case_id="7", evidence_id="evidence-synthetic",
        work_copy_id="copy-synthetic", analysis_id="analysis-synthetic",
        intelligence_run_id="run-synthetic")
    value = GeospatialResult(case_id="7", evidence_id="evidence-synthetic",
        work_copy_id="copy-synthetic", analysis_id="analysis-synthetic",
        intelligence_run_id="run-synthetic", observations=(), source_sha256="c" * 64,
        intelligence_result_sha256="d" * 64,
        generated_at_utc="2026-12-08T12:00:00+00:00")
    result = OperationResult(operation_id="operation-synthetic", state=OperationState.SUCCEEDED,
        value=value, owner_id="geospatial-owner", operation_type="GEOSPATIAL_REVIEW",
        context=context)
    assert GeospatialService.result_matches_context(result, context=context,
        owner_id="geospatial-owner")
