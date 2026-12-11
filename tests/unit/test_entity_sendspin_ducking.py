"""Tests for the Sendspin group volume of the media player entity while LVA ducks the Sendspin player."""

import pytest

from tests.unit import test_entity


class TestMediaPlayerEntitySendspinVolumeWhileDucked:
    _make = staticmethod(test_entity.TestMediaPlayerEntitySendspin._make)  # pylint: disable=protected-access
    _status = staticmethod(test_entity.TestMediaPlayerEntitySendspin._status)  # pylint: disable=protected-access

    def test_ducked_group_volume_is_not_taken_over_while_ducked(self):
        entity = self._make(volume=1.0)
        entity.music_player.set_volume.reset_mock()
        entity.sendspin_player.is_ducking = True
        entity.sendspin_player.lowers_volume = True
        for reported in (100, 51, 50, 49):
            entity.on_sendspin_status(self._status("playing", volume=reported))
            assert entity.volume == 1.0
        entity.music_player.set_volume.assert_not_called()
        entity.sendspin_player.set_volume.assert_not_called()
        entity.server.state.persist_volume.assert_not_called()

    def test_ducked_group_volume_is_not_taken_over_right_after_ducking(self):
        entity = self._make(volume=1.0)
        entity.sendspin_player.is_ducking = True
        entity.sendspin_player.lowers_volume = True
        entity.on_sendspin_status(self._status("playing", volume=50))
        entity.sendspin_player.is_ducking = False
        entity.sendspin_player.lowers_volume = False

        entity.on_sendspin_status(self._status("playing", volume=50))
        assert entity.volume == 1.0

        entity._sendspin_ducking_until = 0.0  # pylint: disable=protected-access
        entity.on_sendspin_status(self._status("playing", volume=50))
        assert entity.volume == 0.5

    def test_volume_set_at_sendspin_while_ducked_becomes_the_satellite_volume(self):
        entity = self._make(volume=1.0)
        entity.sendspin_player.is_ducking = True
        entity.sendspin_player.lowers_volume = True
        entity.on_sendspin_status(self._status("playing", volume=50))
        entity.server.state.broadcast.reset_mock()

        entity.on_sendspin_status(self._status("playing", volume=80))
        assert entity.volume == pytest.approx(0.8)
        entity.music_player.set_volume.assert_called_with(80)
        entity.announce_player.set_volume.assert_called_with(80)
        entity.alarm_player.set_volume.assert_called_with(80)
        entity.server.state.persist_volume.assert_called_with(pytest.approx(0.8))
        entity.server.state.broadcast.assert_called_once()
        entity.sendspin_player.set_volume.assert_called_once_with(80)

    def test_volume_set_at_sendspin_while_ducked_is_compared_with_the_new_ducked_volume(self):
        entity = self._make(volume=1.0)
        entity.sendspin_player.is_ducking = True
        entity.sendspin_player.lowers_volume = True
        entity.on_sendspin_status(self._status("playing", volume=80))
        entity.sendspin_player.set_volume.reset_mock()

        entity.on_sendspin_status(self._status("playing", volume=40))
        assert entity.volume == pytest.approx(0.8)
        entity.sendspin_player.set_volume.assert_not_called()

    def test_volume_set_at_sendspin_while_ducked_follows_the_duck_factor(self):
        entity = self._make(volume=1.0)
        entity.sendspin_player.is_ducking = True
        entity.sendspin_player.lowers_volume = True
        entity.sendspin_player.duck_factor = 0.25
        entity.on_sendspin_status(self._status("playing", volume=50))
        assert entity.volume == 0.5

    def test_mute_at_sendspin_while_ducked_is_taken_over(self):
        entity = self._make(volume=0.5)
        entity.sendspin_player.is_ducking = True
        entity.sendspin_player.lowers_volume = True
        entity.on_sendspin_status(self._status("playing", volume=25, muted=True))
        assert entity.muted is True
        assert entity.volume == 0
        entity.sendspin_player.set_muted.assert_not_called()

        entity.on_sendspin_status(self._status("playing", volume=25, muted=False))
        assert entity.muted is False
        assert entity.volume == 0.5

    def test_volume_set_at_sendspin_while_ducked_without_lowering_it_is_taken_over_as_it_is(self):
        entity = self._make(volume=1.0)
        entity.sendspin_player.is_ducking = True
        entity.on_sendspin_status(self._status("idle", volume=50))
        assert entity.volume == 0.5
        entity.sendspin_player.set_volume.assert_not_called()

    def test_volume_set_at_sendspin_while_ducked_ducks_the_own_music_at_its_share_of_the_new_volume(self):
        entity = self._make(volume=1.0)
        entity.sendspin_player.is_ducking = True
        entity.sendspin_player.lowers_volume = True
        entity.on_sendspin_status(self._status("playing", volume=60))
        entity.music_player.set_volume.assert_called_with(60)
        entity.sendspin_player.set_volume.assert_called_once_with(60)
