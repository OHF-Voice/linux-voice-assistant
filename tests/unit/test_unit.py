"""Unit tests for utility functions."""

from unittest.mock import MagicMock, patch

import pytest

# ---------------------------------------------------------------------------
# get_version()
# ---------------------------------------------------------------------------


class TestGetVersion:
    def setup_method(self):
        """Reset the version cache before each test."""
        import linux_voice_assistant.util as util

        util._version_cache = None

    def test_returns_package_version(self):
        import linux_voice_assistant.util as util

        with patch.object(util, "version", return_value="1.2.3"):
            result = util.get_version()

        assert result == "1.2.3"

    def test_returns_unknown_when_package_metadata_missing(self):
        from importlib.metadata import PackageNotFoundError

        import linux_voice_assistant.util as util

        with patch.object(
            util,
            "version",
            side_effect=PackageNotFoundError,
        ):
            result = util.get_version()

        assert result == "unknown"

    def test_caches_result_after_first_call(self):
        import linux_voice_assistant.util as util

        with patch.object(util, "version", return_value="3.0.0") as mock_version:
            assert util.get_version() == "3.0.0"
            assert util.get_version() == "3.0.0"

        mock_version.assert_called_once()

    def test_returns_cached_value_on_second_call(self):
        import linux_voice_assistant.util as util

        util._version_cache = None

        with patch.object(util, "version", return_value="4.0.0"):
            first = util.get_version()

        second = util.get_version()
        assert first == second == "4.0.0"


# ---------------------------------------------------------------------------
# get_esphome_version()
# ---------------------------------------------------------------------------


class TestGetEsphomeVersion:
    def setup_method(self):
        import linux_voice_assistant.util as util

        util._esphome_version_cache = None

    def test_returns_version_when_package_installed(self):
        import linux_voice_assistant.util as util

        with patch("linux_voice_assistant.util.version", return_value="42.7.0"):
            result = util.get_esphome_version()
        assert result == "42.7.0"

    def test_returns_unknown_when_package_not_installed(self):
        from importlib.metadata import PackageNotFoundError

        import linux_voice_assistant.util as util

        with patch("linux_voice_assistant.util.version", side_effect=PackageNotFoundError):
            result = util.get_esphome_version()
        assert result == "unknown"

    def test_caches_result_after_first_call(self):
        import linux_voice_assistant.util as util

        with patch("linux_voice_assistant.util.version", return_value="1.0.0") as mock_ver:
            util.get_esphome_version()
            util.get_esphome_version()
            mock_ver.assert_called_once()

    def test_returns_cached_value_on_second_call(self):
        import linux_voice_assistant.util as util

        with patch("linux_voice_assistant.util.version", return_value="5.0.0"):
            first = util.get_esphome_version()

        second = util.get_esphome_version()
        assert first == second == "5.0.0"


# ---------------------------------------------------------------------------
# call_all()
# ---------------------------------------------------------------------------


class TestCallAll:
    def test_calls_single_callable(self):
        from linux_voice_assistant.util import call_all

        mock_fn = MagicMock()
        call_all(mock_fn)
        mock_fn.assert_called_once()

    def test_calls_multiple_callables_in_order(self):
        from linux_voice_assistant.util import call_all

        calls = []
        call_all(
            lambda: calls.append(1),
            lambda: calls.append(2),
            lambda: calls.append(3),
        )
        assert calls == [1, 2, 3]

    def test_skips_none_entries(self):
        from linux_voice_assistant.util import call_all

        mock_fn = MagicMock()
        call_all(None, mock_fn, None)
        mock_fn.assert_called_once()

    def test_all_none_does_nothing(self):
        from linux_voice_assistant.util import call_all

        call_all(None, None, None)

    def test_empty_args_does_nothing(self):
        from linux_voice_assistant.util import call_all

        call_all()

    def test_none_mixed_with_callables_calls_only_non_none(self):
        from linux_voice_assistant.util import call_all

        results = []
        call_all(None, lambda: results.append("a"), None, lambda: results.append("b"))
        assert results == ["a", "b"]


# ---------------------------------------------------------------------------
# get_default_interface() and get_default_ipv4()
# ---------------------------------------------------------------------------


class TestGetDefaultInterface:
    def test_returns_interface_name_from_gateway(self):
        import linux_voice_assistant.util as util

        with patch("linux_voice_assistant.util.netifaces") as mock_netifaces:
            # Set AF_INET before building the dict so the key matches
            mock_netifaces.AF_INET = 2
            mock_netifaces.default_gateway.return_value = {2: ("192.168.1.1", "eth0")}
            result = util.get_default_interface()
        assert result == "eth0"

    def test_returns_none_when_no_gateway(self):
        import linux_voice_assistant.util as util

        with patch("linux_voice_assistant.util.netifaces") as mock_netifaces:
            mock_netifaces.default_gateway.return_value = {}
            result = util.get_default_interface()
        assert result is None

    def test_returns_none_when_no_ipv4_gateway(self):
        import linux_voice_assistant.util as util

        with patch("linux_voice_assistant.util.netifaces") as mock_netifaces:
            mock_netifaces.AF_INET = 2
            # Only a non-IPv4 gateway present
            mock_netifaces.default_gateway.return_value = {99: ("10.0.0.1", "eth1")}
            result = util.get_default_interface()
        assert result is None


class TestGetDefaultIpv4:
    def test_returns_ip_for_interface(self):
        import linux_voice_assistant.util as util

        with patch("linux_voice_assistant.util.netifaces") as mock_netifaces:
            mock_netifaces.AF_INET = 2
            mock_netifaces.ifaddresses.return_value = {2: [{"addr": "192.168.1.50"}]}
            result = util.get_default_ipv4("eth0")
        assert result == "192.168.1.50"

    def test_returns_none_for_empty_interface(self):
        import linux_voice_assistant.util as util

        result = util.get_default_ipv4("")
        assert result is None

    def test_returns_none_for_none_interface(self):
        import linux_voice_assistant.util as util

        result = util.get_default_ipv4(None)
        assert result is None

    def test_returns_none_when_no_ipv4_address(self):
        import linux_voice_assistant.util as util

        with patch("linux_voice_assistant.util.netifaces") as mock_netifaces:
            mock_netifaces.AF_INET = 2
            mock_netifaces.ifaddresses.return_value = {}
            result = util.get_default_ipv4("eth0")
        assert result is None


class TestResolveMacAddress:
    def test_given_one_is_used_lowercase(self):
        import linux_voice_assistant.util as util

        with patch("linux_voice_assistant.util.get_mac_address") as mock_get:
            result = util.resolve_mac_address("02:AB:00:00:00:01", "eth0")
        assert result == "02:ab:00:00:00:01"
        mock_get.assert_not_called()

    def test_invalid_one_is_refused(self):
        import pytest

        import linux_voice_assistant.util as util

        with pytest.raises(ValueError):
            util.resolve_mac_address("02:ab:00:00:00", "eth0")

    def test_default_is_the_interfaces(self):
        import linux_voice_assistant.util as util

        with patch("linux_voice_assistant.util.get_mac_address", return_value="aa:bb:cc:dd:ee:ff") as mock_get:
            result = util.resolve_mac_address(None, "eth0")
        assert result == "aa:bb:cc:dd:ee:ff"
        mock_get.assert_called_once_with(interface="eth0")

    def test_no_interface_mac_is_an_error(self):
        import pytest

        import linux_voice_assistant.util as util

        with patch("linux_voice_assistant.util.get_mac_address", return_value=None):
            with pytest.raises(ValueError):
                util.resolve_mac_address(None, "eth0")


class TestWarnAboutRemovedOptions:
    def test_no_warning_when_options_are_not_given(self, caplog):
        from linux_voice_assistant.util import warn_about_removed_options

        with caplog.at_level("WARNING"):
            warn_about_removed_options(None, None)
        assert caplog.text == ""

    def test_warns_about_wake_word_dir(self, caplog):
        from linux_voice_assistant.util import warn_about_removed_options

        with caplog.at_level("WARNING"):
            warn_about_removed_options("/app/wakewords/custom", None)
        assert "--wake-word-dir (WAKE_WORD_DIR) '/app/wakewords/custom' is ignored" in caplog.text
        assert "--download-dir" not in caplog.text

    def test_warns_about_download_dir(self, caplog):
        from linux_voice_assistant.util import warn_about_removed_options

        with caplog.at_level("WARNING"):
            warn_about_removed_options(None, "/app/local")
        assert "--download-dir '/app/local' is ignored" in caplog.text
        assert "--wake-word-dir" not in caplog.text

    def test_warns_about_enable_remote_unmute(self, caplog):
        from linux_voice_assistant.util import warn_about_removed_options

        with caplog.at_level("WARNING"):
            warn_about_removed_options(None, None, enable_remote_unmute=0)
        assert "--enable-remote-unmute (ENABLE_REMOTE_UNMUTE) '0' is deprecated. Use --enable-remote-mute (ENABLE_REMOTE_MUTE)" in caplog.text

    def test_does_not_warn_about_enable_remote_unmute_when_not_given(self, caplog):
        from linux_voice_assistant.util import warn_about_removed_options

        with caplog.at_level("WARNING"):
            warn_about_removed_options(None, None)
        assert "enable-remote-unmute" not in caplog.text

    @pytest.mark.parametrize(
        "enable_remote_mute,enable_remote_unmute,expected",
        [(0, None, False), (1, None, True), (0, 0, False), (0, 1, True), (1, 0, True), (1, 1, True)],
    )
    def test_remote_mute_enabled_by_the_option_or_the_deprecated_one(self, enable_remote_mute, enable_remote_unmute, expected):
        from linux_voice_assistant.util import remote_mute_enabled

        assert remote_mute_enabled(enable_remote_mute, enable_remote_unmute) is expected

    def test_warns_about_peripheral_startup_wait(self, caplog):
        from linux_voice_assistant.util import warn_about_removed_options

        with caplog.at_level("WARNING"):
            warn_about_removed_options(None, None, peripheral_startup_wait="2.0")
        assert "--peripheral-startup-wait (PERIPHERAL_STARTUP_WAIT) '2.0' is ignored. LVA no longer waits for peripherals" in caplog.text
        assert "--download-dir" not in caplog.text
