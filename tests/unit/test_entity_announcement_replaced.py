"""Unit tests for an announcement replaced on the shared announce player."""

from unittest.mock import MagicMock, patch

from aioesphomeapi.model import MediaPlayerState

from .test_entity import make_media_player


def _entity_with_music(playing):
    entity = make_media_player()
    entity.music_player.is_paused = False
    entity.music_player.is_playing = playing
    return entity


def _announce(entity):
    msgs = list(entity.play("http://example.com/tts.mp3", announcement=True))
    done_callback = entity.announce_player.play.call_args.kwargs["done_callback"]
    return msgs, done_callback


def test_announcement_asks_the_shared_player_to_end_it_when_replaced():
    # Without this, a voice reply that replaces the announcement leaves the entity in ANNOUNCING
    entity = _entity_with_music(playing=False)

    _announce(entity)

    assert entity.announce_player.play.call_args.kwargs["done_on_supersede"] is True


def test_callback_of_a_replaced_announcement_keeps_the_new_one():
    entity = _entity_with_music(playing=True)

    _, first_done = _announce(entity)
    _, second_done = _announce(entity)
    first_done()

    assert entity.state == MediaPlayerState.ANNOUNCING
    assert entity.announcing is True
    entity._ducking.unduck.assert_not_called()

    second_done()
    assert entity.state == MediaPlayerState.PLAYING
    assert entity.announcing is False
    entity._ducking.unduck.assert_called_once_with(owner="media_announcement")


def test_caller_callback_of_a_replaced_announcement_is_called():
    entity = _entity_with_music(playing=False)
    caller_callback = MagicMock()

    list(entity.play("http://example.com/one.mp3", announcement=True, done_callback=caller_callback))
    first_done = entity.announce_player.play.call_args.kwargs["done_callback"]
    _announce(entity)
    first_done()

    caller_callback.assert_called_once()


def test_announcement_on_a_real_shared_player_returns_to_idle():
    from linux_voice_assistant.player.state import PlayerState

    lib_player = MagicMock()
    lib_player.state.return_value = PlayerState.PLAYING
    with patch("linux_voice_assistant.mpv_player.LibMpvPlayer", return_value=lib_player):
        from linux_voice_assistant.mpv_player import MpvMediaPlayer

        shared = MpvMediaPlayer(device=None, name="tts")
    entity = _entity_with_music(playing=False)
    entity.announce_player = shared

    list(entity.play("http://example.com/announcement.mp3", announcement=True))
    assert entity.state == MediaPlayerState.ANNOUNCING

    shared.play("http://example.com/voice-reply.mp3", done_callback=MagicMock())

    assert entity.state == MediaPlayerState.IDLE
    assert entity.announcing is False
