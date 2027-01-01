"""Unit tests for the command line options of the Voice Incubator mode."""

import pytest

from linux_voice_assistant.incubator.options import (
    PERIPHERAL_PORT_WITH_INCUBATOR,
    incubator_settings,
    parse_output_rates,
    peripheral_port_for_incubator,
)


class TestParseOutputRates:
    def test_the_default(self):
        assert parse_output_rates("16000,48000") == (16000, 48000)

    def test_16_khz_is_always_offered_and_first(self):
        assert parse_output_rates("48000") == (16000, 48000)
        assert parse_output_rates("") == (16000,)

    def test_duplicates_and_spaces(self):
        assert parse_output_rates(" 48000, 16000 ,48000,,") == (16000, 48000)

    def test_the_order_given_is_kept(self):
        assert parse_output_rates("48000,24000") == (16000, 48000, 24000)

    @pytest.mark.parametrize("text", ["abc", "16000;48000", "1.5"])
    def test_something_that_is_not_a_rate(self, text):
        with pytest.raises(ValueError, match="not a sample rate"):
            parse_output_rates(text)

    @pytest.mark.parametrize("text", ["100", "7999", "96001", "-16000"])
    def test_a_rate_out_of_range(self, text):
        with pytest.raises(ValueError, match="Hz is not between"):
            parse_output_rates(text)


class TestPeripheralPort:
    def test_both_default_to_6055_so_the_peripheral_api_moves(self):
        assert peripheral_port_for_incubator(6055, 6055) == PERIPHERAL_PORT_WITH_INCUBATOR == 6060

    def test_different_ports_are_kept(self):
        assert peripheral_port_for_incubator(7000, 6055) == 7000
        assert peripheral_port_for_incubator(6055, 6100) == 6055

    def test_nothing_moves_without_a_peripheral_api(self):
        assert peripheral_port_for_incubator(6055, 6055, peripheral_api_enabled=False) == 6055

    def test_the_moved_port_must_not_be_the_port_of_the_satellite(self):
        with pytest.raises(ValueError, match="different ports"):
            peripheral_port_for_incubator(6060, 6060)


class TestIncubatorSettings:
    def test_the_defaults_of_the_command_line(self):
        settings = incubator_settings(6055, 1500, "16000,48000", 30.0)
        assert (settings.port, settings.preroll_ms, settings.output_sample_rates, settings.call_timeout_seconds) == (6055, 1500, (16000, 48000), 30.0)
        assert settings.output_device is None

    def test_host_and_output_device_are_passed_on(self):
        settings = incubator_settings(6055, 1500, "16000", 0, host="192.168.1.5", output_device="pulse/speaker")
        assert (settings.host, settings.output_device, settings.call_timeout_seconds) == ("192.168.1.5", "pulse/speaker", 0)

    @pytest.mark.parametrize("port", [0, -1, 65536])
    def test_a_port_that_does_not_exist(self, port):
        with pytest.raises(ValueError, match="--incubator-port"):
            incubator_settings(port, 1500, "16000", 30.0)

    @pytest.mark.parametrize("preroll", [-1, 5001])
    def test_a_preroll_out_of_range(self, preroll):
        with pytest.raises(ValueError, match="--incubator-preroll-ms"):
            incubator_settings(6055, preroll, "16000", 30.0)

    def test_a_negative_timeout(self):
        with pytest.raises(ValueError, match="--incubator-call-timeout"):
            incubator_settings(6055, 1500, "16000", -1.0)

    def test_a_bad_rate_is_reported(self):
        with pytest.raises(ValueError, match="--incubator-output-rates"):
            incubator_settings(6055, 1500, "loud", 30.0)

    def test_a_short_preroll_is_allowed_with_a_warning(self, caplog):
        settings = incubator_settings(6055, 500, "16000", 30.0)
        assert settings.preroll_ms == 500
        assert "may not be able to check the wake word" in caplog.text

    def test_no_warning_for_the_recommended_preroll(self, caplog):
        incubator_settings(6055, 1500, "16000", 30.0)
        assert "wake word" not in caplog.text
