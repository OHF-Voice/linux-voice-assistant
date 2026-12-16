"""Tests for the number entity Duck volume reduction and how the satellite creates it."""

import logging

from aioesphomeapi.api_pb2 import (  # type: ignore[attr-defined]  # pylint: disable=no-name-in-module
    ListEntitiesNumberResponse,
    ListEntitiesRequest,
    NumberCommandRequest,
    NumberStateResponse,
    SubscribeHomeAssistantStatesRequest,
)
from aioesphomeapi.model import EntityCategory, NumberMode

from linux_voice_assistant.entity import DuckVolumeReductionNumberEntity
from tests.unit.conftest import make_extra_connection, make_satellite


def make_entity(value=50):
    stored = {"value": value}

    def set_value(new_value):
        stored["value"] = max(0, min(100, int(round(new_value))))

    entity = DuckVolumeReductionNumberEntity(
        server=None,
        key=7,
        name="Duck volume reduction",
        object_id="duck_volume_reduction",
        get_value=lambda: stored["value"],
        set_value=set_value,
    )
    return entity, stored


def test_list_entities_describes_a_percent_slider():
    entity, _ = make_entity()
    responses = list(entity.handle_message(ListEntitiesRequest()))
    assert len(responses) == 1
    response = responses[0]
    assert isinstance(response, ListEntitiesNumberResponse)
    assert response.name == "Duck volume reduction"
    assert response.object_id == "duck_volume_reduction"
    assert (response.min_value, response.max_value, response.step) == (0.0, 100.0, 1.0)
    assert response.unit_of_measurement == "%"
    assert response.mode == NumberMode.SLIDER
    assert response.entity_category == EntityCategory.CONFIG


def test_command_sets_the_value_and_reports_the_stored_one(caplog):
    entity, stored = make_entity()
    with caplog.at_level(logging.DEBUG):
        responses = list(entity.handle_message(NumberCommandRequest(key=7, state=120.0)))
    assert stored["value"] == 100
    assert responses == [NumberStateResponse(key=7, state=100.0)]
    assert "Duck volume reduction changed in Home Assistant: 50 % => 120.0 %" in caplog.text


def test_command_for_another_key_is_ignored():
    entity, stored = make_entity()
    assert not list(entity.handle_message(NumberCommandRequest(key=8, state=10.0)))
    assert stored["value"] == 50


def test_subscribe_reports_the_current_value():
    entity, stored = make_entity()
    stored["value"] = 30
    assert list(entity.handle_message(SubscribeHomeAssistantStatesRequest())) == [NumberStateResponse(key=7, state=30.0)]


def test_satellite_creates_the_entity_and_wires_it_to_the_state(tmp_path):
    sat = make_satellite(tmp_path)
    entity = sat.state.duck_volume_reduction_entity
    assert isinstance(entity, DuckVolumeReductionNumberEntity)
    assert entity.key == sat.state.entities.index(entity)

    list(entity.handle_message(NumberCommandRequest(key=entity.key, state=70.0)))
    assert sat.state.duck_volume_reduction == 70
    assert sat.state.preferences.duck_volume_reduction == 70


def test_satellite_reuses_the_entity_on_reconnect(tmp_path):
    sat = make_satellite(tmp_path)
    entity = sat.state.duck_volume_reduction_entity

    second = make_extra_connection(sat.state)

    assert second.state.duck_volume_reduction_entity is entity
    assert entity.server is second
    assert sat.state.entities.count(entity) == 1
