"""TS0013-BS feedback, including restart with the same simulated NVM."""

import os
from pathlib import Path

import pytest

from tests.client import StubProc
from tests.conftest import Device
from tests import zcl_consts as z

CFG = "5e5ptb24;TS0013-BS;LD2;SB6u;RD3;IC3;SA0u;RD7;IC2;SA1u;RC0;IB5;M;"
ONOFF = z.ZCL_CLUSTER_ON_OFF
SWITCH = z.ZCL_CLUSTER_ON_OFF_SWITCH_CONFIG
MODE = z.ZCL_ATTR_ONOFF_INDICATOR_MODE
FOLLOW = z.ZCL_ONOFF_INDICATOR_MODE_FOLLOW_BOUND
SAME = z.ZCL_ONOFF_INDICATOR_MODE_SAME


def settings():
    for ep in (1, 2, 3):
        yield ep, SWITCH, z.ZCL_ATTR_ONOFF_CONFIGURATION_SWITCH_MODE, 1
        yield ep, SWITCH, z.ZCL_ATTR_ONOFF_CONFIGURATION_SWITCH_ACTIONS, 2
        yield ep, SWITCH, z.ZCL_ATTR_ONOFF_CONFIGURATION_SWITCH_RELAY_INDEX, ep
        yield ep, SWITCH, z.ZCL_ATTR_ONOFF_CONFIGURATION_SWITCH_RELAY_MODE, 3 if ep == 3 else 2
        yield ep, SWITCH, z.ZCL_ATTR_ONOFF_CONFIGURATION_SWITCH_BINDING_MODE, 1 if ep == 2 else 3
        yield ep, SWITCH, z.ZCL_ATTR_ONOFF_CONFIGURATION_SWITCH_LONG_PRESS_DUR, 800
        yield ep, SWITCH, z.ZCL_ATTR_ONOFF_CONFIGURATION_SWITCH_LEVEL_MOVE_RATE, 248 if ep == 2 else 50
        yield ep + 3, ONOFF, z.ZCL_ATTR_START_UP_ONOFF, 0


def check_settings(dev, follow):
    for ep, cluster, attr, value in settings():
        assert dev.read_zigbee_attr(ep, cluster, attr) == str(value), (ep, cluster, attr)
    for ep in (4, 5, 6):
        assert dev.read_zigbee_attr(ep, ONOFF, MODE) == str(FOLLOW if follow and ep < 6 else SAME)
        assert dev.zcl_relay_get(ep) == "0"


def test_ts0013_restart_and_restore_legacy_modes():
    # Supply a separately built 1.1.3 stub to exercise both actual code versions.
    legacy = os.getenv("TS0013_LEGACY_STUB", "./build/stub/stub_device")
    with StubProc(cmd=[legacy], device_config=CFG) as proc:
        dev = Device(proc)
        for setting in settings():
            dev.write_zigbee_attr(*setting)
        for ep in (4, 5, 6):
            dev.write_zigbee_attr(ep, ONOFF, MODE, SAME)
        check_settings(dev, False)
    with StubProc(device_config=CFG) as proc:
        dev = Device(proc)
        check_settings(dev, False)
        for ep in (4, 5):
            dev.write_zigbee_attr(ep, ONOFF, MODE, FOLLOW)
        assert proc.exec("bound_onoff 2 1").ok
        assert dev.get_gpio("C2", refresh=True)
    with StubProc(device_config=CFG) as proc:
        dev = Device(proc)
        check_settings(dev, True)
        for state in (1, 0, 1):
            assert proc.exec(f"bound_onoff 1 {state}").ok
            assert dev.get_gpio("C3", refresh=True) == bool(state)
        dev.set_network(2)
        dev.set_network(1)
        dev.step_time(1000)
        assert dev.get_gpio("C3", refresh=True)
        for ep in (4, 5):
            dev.write_zigbee_attr(ep, ONOFF, MODE, SAME)
        check_settings(dev, False)
    with StubProc(cmd=[legacy], device_config=CFG) as proc:
        dev = Device(proc)
        check_settings(dev, False)
        dev.click_button("A1")
        assert dev.get_gpio("B5", refresh=True) and dev.get_gpio("C0", refresh=True)


def test_ts0013_feedback_no_relay_pulses_no_flash_writes():
    with StubProc(device_config=CFG) as proc:
        dev = Device(proc)
        for ep in (4, 5):
            dev.write_zigbee_attr(ep, ONOFF, MODE, FOLLOW)
        # Remapping a button to another relay must not move its indicator.
        dev.write_zigbee_attr(1, SWITCH, z.ZCL_ATTR_ONOFF_CONFIGURATION_SWITCH_RELAY_INDEX, 3)

        def snapshot():
            return {p: (p.stat().st_mtime_ns, p.read_bytes()) for p in Path("stub_nvm_data").glob("*")}

        before = snapshot()
        assert before
        events = []
        proc.on_event.append(events.append)
        dev.clear_events()
        for ep, state in [(1, 1), (2, 1), (1, 0), (2, 0)] * 32:
            led = "C3" if ep == 1 else "C2"
            events.clear()
            assert proc.exec(f"bound_onoff {ep} {state}").ok
            assert dev.get_gpio(led, refresh=True) == bool(state)
            pins = [int(e.payload["pin"]) for e in events if e.kind == "gpio"]
            assert pins == [dev._parse_pin(led)]
            events.clear()
            assert proc.exec(f"bound_onoff {ep} {state}").ok
            assert not [e for e in events if e.kind in ("gpio", "zcl_attr_change")]
        assert snapshot() == before
        assert not dev.zcl_list_cmds()


@pytest.mark.parametrize("mode", [SAME, z.ZCL_ONOFF_INDICATOR_MODE_OPPOSITE,
                                  z.ZCL_ONOFF_INDICATOR_MODE_MANUAL,
                                  z.ZCL_ONOFF_INDICATOR_MODE_MANUAL_NO_FLASH])
def test_unrelated_modes_ignore_feedback(mode):
    with StubProc(device_config=CFG) as proc:
        dev = Device(proc)
        dev.write_zigbee_attr(4, ONOFF, MODE, mode)
        for turn in (dev.zcl_relay_on, dev.zcl_relay_off):
            turn(4)
            before = dev.get_gpio("C3", refresh=True)
            assert proc.exec(f"bound_onoff 1 {int(not before)}").ok
            assert dev.get_gpio("C3", refresh=True) == before


def test_ts0013_toggle_timing_and_feedback_during_hold():
    with StubProc(device_config=CFG) as proc:
        dev = Device(proc)
        for setting in settings():
            dev.write_zigbee_attr(*setting)
        for ep, button, led, relay in [(1, "B6", "C3", "D3"), (2, "A0", "C2", "D7")]:
            dev.write_zigbee_attr(ep + 3, ONOFF, MODE, FOLLOW)
            dev.clear_events()
            dev.press_button(button)
            dev.status()  # Drain events dispatched after the step_time response.
            assert len(dev.zcl_list_cmds(ep, ONOFF)) == (ep == 2)
            dev.release_button(button)
            dev.status()
            assert [e.cmd for e in dev.zcl_list_cmds(ep, ONOFF)] == [z.ZCL_CMD_ONOFF_TOGGLE]
            assert not dev.get_gpio(relay, refresh=True)
            dev.clear_events()
            dev.press_button(button)
            dev.status()  # Drain events dispatched after the step_time response.
            dev.step_time(680)
            assert proc.exec(f"bound_onoff {ep} 1").ok
            assert dev.get_gpio(led, refresh=True)
            assert not dev.get_gpio(relay, refresh=True)
            dev.step_time(180)
            assert dev.get_gpio(relay, refresh=True)
            assert proc.exec(f"bound_onoff {ep} 0").ok
            dev.release_button(button)
            dev.status()
            assert not dev.get_gpio(led, refresh=True)
            assert dev.get_gpio(relay, refresh=True)
            assert [e.cmd for e in dev.zcl_list_cmds(ep, ONOFF)] == (
                [z.ZCL_CMD_ONOFF_TOGGLE] if ep == 2 else []
            )


def test_feedback_preferences_survive_115_roundtrip():
    old = os.getenv("TS0013_LEGACY_STUB", "./build/stub/stub_device")
    with StubProc(device_config=CFG) as proc:
        dev = Device(proc)
        for setting in settings():
            dev.write_zigbee_attr(*setting)
        for ep in (1, 2, 3):
            assert dev.read_zigbee_attr(ep, SWITCH, 0xff07) == ("1" if ep < 3 else "0")
            assert dev.read_zigbee_attr(ep, SWITCH, 0xff08) == ("15" if ep < 3 else "0")
            for attr in (0xff09, 0xff0a, 0xff0b):
                assert dev.read_zigbee_attr(ep, SWITCH, attr) == "0"
            dev.write_zigbee_attr(ep + 3, ONOFF, MODE, FOLLOW if ep < 3 else SAME)
        dev.write_zigbee_attr(1, SWITCH, 0xff07, 0)
        dev.write_zigbee_attr(1, SWITCH, 0xff08, 0)
        dev.write_zigbee_attr(2, SWITCH, 0xff08, 3600)
    with StubProc(cmd=[old], device_config=CFG) as proc:
        dev = Device(proc)
        check_settings(dev, True)
        assert proc.exec("bound_onoff 2 1").ok
        assert dev.get_gpio("C2", refresh=True)
    with StubProc(device_config=CFG) as proc:
        dev = Device(proc)
        check_settings(dev, True)
        assert dev.read_zigbee_attr(1, SWITCH, 0xff07) == "0"
        assert dev.read_zigbee_attr(1, SWITCH, 0xff08) == "0"
        assert dev.read_zigbee_attr(2, SWITCH, 0xff07) == "1"
        assert dev.read_zigbee_attr(2, SWITCH, 0xff08) == "3600"
