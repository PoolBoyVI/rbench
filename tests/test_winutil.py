import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import ctypes
import datetime
import re
import subprocess
import threading
import time
import unittest
import uuid
from unittest import mock

from rbench import winutil


def sleeper(seconds=30):
    return subprocess.Popen([sys.executable, "-I", "-c", "import time; time.sleep(%d)" % seconds],
                            stdin=subprocess.DEVNULL, creationflags=winutil.CREATE_NO_WINDOW)


class ClockTest(unittest.TestCase):
    def test_qpc(self):
        hz = winutil.qpc_hz()
        self.assertGreater(hz, 0)
        first = winutil.qpc()
        time.sleep(0.02)
        second = winutil.qpc()
        self.assertGreater(second, first)
        self.assertAlmostEqual((second - first) / hz, 0.02, delta=0.015)

    def test_utc_text(self):
        moment = datetime.datetime(2026, 12, 15, 6, 15, 0, 123456, tzinfo=datetime.timezone.utc)
        self.assertEqual(winutil.utc_iso(moment), "2026-12-15T06:15:00Z")
        self.assertEqual(winutil.utc_iso(moment, micro=True), "2026-12-15T06:15:00.123456Z")
        self.assertEqual(winutil.utc_stamp(moment), "20261215T061500Z")
        self.assertLess(abs((winutil.utc_now() - datetime.datetime.now(datetime.timezone.utc)).total_seconds()), 2)

    def test_clock_pair(self):
        before = winutil.qpc()
        pair = winutil.clock_pair()
        after = winutil.qpc()
        self.assertTrue(before <= pair["qpc"] <= after)
        self.assertRegex(pair["utc"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{6}Z$")
        second = winutil.clock_pair()
        utc = [datetime.datetime.strptime(p["utc"], "%Y-%m-%dT%H:%M:%S.%fZ") for p in (pair, second)]
        clock_s = (second["qpc"] - pair["qpc"]) / winutil.qpc_hz()
        self.assertAlmostEqual((utc[1] - utc[0]).total_seconds(), clock_s, delta=0.002)


class ProcessTest(unittest.TestCase):
    def test_own_process(self):
        me = [p for p in winutil.list_processes() if p["pid"] == os.getpid()]
        self.assertEqual(len(me), 1)
        self.assertEqual(me[0]["name"].lower(), os.path.basename(sys.executable).lower())
        self.assertIn(os.getpid(), [p["pid"] for p in winutil.processes_named([me[0]["name"].upper()])])
        self.assertTrue(winutil.pid_alive(os.getpid()))
        self.assertEqual(os.path.normcase(winutil.process_image(os.getpid())), os.path.normcase(sys.executable))
        started = winutil.process_start_time(os.getpid())
        self.assertIsInstance(started, int)
        self.assertEqual(winutil.process_start_time(os.getpid()), started)
        self.assertIsInstance(winutil.is_elevated(), bool)

    def test_child_lifecycle(self):
        child = sleeper()
        try:
            self.assertTrue(winutil.pid_alive(child.pid))
            self.assertFalse(winutil.wait_pid(child.pid, 0.05))
            self.assertTrue(winutil.terminate_pid(child.pid))
            self.assertTrue(winutil.wait_pid(child.pid, 5))
            child.wait(5)
            self.assertFalse(winutil.pid_alive(child.pid))
            self.assertTrue(winutil.wait_pid(child.pid, 0))
        finally:
            if child.poll() is None:
                child.kill()
        self.assertFalse(winutil.pid_alive(0))
        self.assertIsNone(winutil.find_main_window(child.pid))

    def test_job_object_ends_its_processes_when_closed(self):
        job = winutil.kill_on_close_job()
        self.assertTrue(job)
        child = sleeper()
        try:
            self.assertTrue(winutil.assign_to_job(job, child._handle))
            winutil.close_handle(job)
            child.wait(5)
            self.assertIsNotNone(child.returncode)
        finally:
            if child.poll() is None:
                child.kill()

    def test_path_is_under(self):
        self.assertTrue(winutil.path_is_under(r"C:\bench\hosts\vodka-shvi\vodka.exe", r"C:\Bench\Hosts"))
        self.assertTrue(winutil.path_is_under(r"C:\bench\hosts\a", "C:\\bench\\hosts\\"))
        self.assertFalse(winutil.path_is_under(r"C:\bench\hosts-old\vodka.exe", r"C:\bench\hosts"))
        self.assertFalse(winutil.path_is_under(r"C:\bench\hosts", r"C:\bench\hosts"))
        self.assertFalse(winutil.path_is_under(None, r"C:\bench"))
        self.assertFalse(winutil.path_is_under(r"C:\x", ""))


class MachineTest(unittest.TestCase):
    def test_machine_state(self):
        state = winutil.machine_state(0.1)
        for key in ("gpu", "driver", "display", "on_battery", "power_plan", "quiet", "cpu_load_percent",
                    "gpu_utilization_percent", "sample_s"):
            self.assertIn(key, state)
        self.assertIn(state["on_battery"], (True, False, None))
        if state["display"] is not None:
            self.assertRegex(state["display"], r"^\d+x\d+@\d+$")
        if state["cpu_load_percent"] is not None:
            self.assertTrue(0 <= state["cpu_load_percent"] <= 100)
            self.assertIsInstance(state["quiet"], bool)

    def test_keep_awake_and_console_handler(self):
        winutil.keep_awake(True)
        winutil.keep_awake(False)
        token = winutil.add_console_close_handler(lambda event: None)
        winutil.remove_console_close_handler(token)
        winutil.remove_console_close_handler(None)

    def test_windows_of_a_process_without_windows(self):
        self.assertEqual(winutil.windows_of(os.getpid()), [])
        self.assertFalse(winutil.is_window(0))
        self.assertFalse(winutil.is_window(None))


GUIDS = dict(winutil.POWER_SETTINGS)


def setting_buffer(guid_text, value, length=4, kind_guid=None):
    """A POWERBROADCAST_SETTING as Windows passes it to the callback."""
    raw = uuid.UUID(kind_guid or guid_text).bytes_le + length.to_bytes(4, "little") + value.to_bytes(4, "little")
    return ctypes.create_string_buffer(raw, len(raw))


class StandInPowrprof:
    """Stands in for powrprof.dll: delivers the given values through the registered callback, on the calling
    thread or on a thread of its own after a delay, as Windows does."""

    def __init__(self, values=None, code=0, raises=None, delay_s=None, garbage=False):
        self.values = values or {}
        self.code, self.raises, self.delay_s, self.garbage = code, raises, delay_s, garbage
        self.registered, self.unregistered, self.keep, self.threads = [], [], [], []

    def PowerSettingRegisterNotification(self, guid_ref, flags, params_ref, handle_ref):
        if self.raises is not None:
            raise self.raises
        if self.code:
            return self.code
        assert flags == 2
        text = str(uuid.UUID(bytes_le=bytes(guid_ref._obj)))
        params = params_ref._obj
        handle_ref._obj.value = 1000 + len(self.registered)
        self.registered.append(handle_ref._obj.value)
        if text in self.values:
            buffers = [(0x8013, setting_buffer(text, self.values[text]))]
            if self.garbage:
                # After the real value: were any of these taken, the value would change.
                buffers += [(0x8013, setting_buffer(text, 5, length=0)),                       # no data
                            (0x8013, setting_buffer(text, 6, kind_guid=str(uuid.uuid4()))),  # another setting
                            (0x8012, setting_buffer(text, 7))]                               # another message
            self.keep += [buffer for _, buffer in buffers]

            def deliver():
                if self.delay_s:
                    time.sleep(self.delay_s)
                params.Callback(params.Context, 0x8013, None)
                for kind, buffer in buffers:
                    params.Callback(params.Context, kind, ctypes.addressof(buffer))

            if self.delay_s:
                thread = threading.Thread(target=deliver)
                thread.start()
                self.threads.append(thread)
            else:
                deliver()
        return 0

    def PowerSettingUnregisterNotification(self, handle):
        self.unregistered.append(handle.value)
        return 0


class StandInDisplayConfig:
    """Stands in for user32's display configuration functions. Each display is (technology of the path,
    technology of the target name or None when that call fails, width, height, refresh numerator, denominator,
    friendly name)."""

    def __init__(self, displays, sizes_code=0, query_codes=(0,), query_raises=None):
        self.displays, self.sizes_code, self.query_codes = displays, sizes_code, list(query_codes)
        self.query_raises = query_raises

    def GetDisplayConfigBufferSizes(self, flags, path_count, mode_count):
        assert flags == 2
        if self.sizes_code:
            return self.sizes_code
        path_count._obj.value = mode_count._obj.value = len(self.displays)
        return 0

    def QueryDisplayConfig(self, flags, path_count, paths, mode_count, modes, topology):
        if self.query_raises is not None:
            raise self.query_raises
        code = self.query_codes.pop(0) if len(self.query_codes) > 1 else self.query_codes[0]
        if code:
            return code
        for index, (path_tech, _, width, height, numerator, denominator, _) in enumerate(self.displays):
            paths[index].sourceInfo.modeInfoIdx = index
            paths[index].targetInfo.id = index
            paths[index].targetInfo.outputTechnology = path_tech
            paths[index].targetInfo.refreshRate.Numerator = numerator
            paths[index].targetInfo.refreshRate.Denominator = denominator
            modes[index].infoType = 1
            modes[index].mode.sourceMode.width = width
            modes[index].mode.sourceMode.height = height
        return 0

    def DisplayConfigGetDeviceInfo(self, header_ref):
        header = header_ref._obj
        assert header.type == 2 and header.size == ctypes.sizeof(winutil._TARGET_DEVICE_NAME)
        _, name_tech, _, _, _, _, name = self.displays[header.id]
        if name_tech is None:
            return 31
        target = winutil._TARGET_DEVICE_NAME.from_address(ctypes.addressof(header))
        target.outputTechnology = name_tech
        target.monitorFriendlyDeviceName = name
        return 0


class DisplayStateTest(unittest.TestCase):
    def test_structure_sizes_match_the_windows_headers(self):
        self.assertEqual(ctypes.sizeof(winutil._PATH_INFO), 72)
        self.assertEqual(ctypes.sizeof(winutil._MODE_INFO), 64)
        self.assertEqual(ctypes.sizeof(winutil._DEVICE_INFO_HEADER), 20)
        self.assertEqual(ctypes.sizeof(winutil._TARGET_DEVICE_NAME), 420)
        self.assertEqual(winutil._POWERBROADCAST_SETTING.Data.offset, 20)

    def test_the_real_display_state_has_its_shape(self):
        # This PC's real state, whatever the lid is: only the shape is checked.
        started = time.perf_counter()
        state = winutil.display_state()
        self.assertLess(time.perf_counter() - started, 3.0)
        self.assertEqual(set(state), {"lid", "console_display", "monitor_power", "monitors", "shown", "shown_reason",
                                      "reasons", "source", "utc"})
        self.assertIn(state["lid"], ("open", "closed", None))
        self.assertIn(state["console_display"], ("on", "off", "dimmed", None))
        self.assertIn(state["monitor_power"], ("on", "off", None))
        self.assertIn(state["shown"], (True, False, None))
        self.assertIsInstance(state["shown_reason"], str)
        self.assertEqual(state["source"], "windows")
        for field in ("lid", "console_display", "monitor_power", "monitors"):
            if state[field] is None:
                self.assertIn(field, state["reasons"])
        for monitor in state["monitors"] or []:
            self.assertEqual(set(monitor), {"technology", "internal", "name", "width", "height", "refresh_hz"})
            self.assertIsInstance(monitor["internal"], bool)
        self.assertEqual(winutil._power_listeners, {})

    def test_values_through_the_callback_and_every_handle_unregistered(self):
        values = {GUIDS["lid"]: 0, GUIDS["console_display"]: 1, GUIDS["monitor_power"]: 1}
        for options in ({}, {"delay_s": 0.05}, {"garbage": True}):
            api = StandInPowrprof(values, **options)
            displays = StandInDisplayConfig([(0x80000000, 0x80000000, 2560, 1600, 165000, 1000, "")])
            with mock.patch.object(winutil, "_powrprof", return_value=api), \
                    mock.patch.object(winutil, "_displayconfig", return_value=displays):
                started = time.perf_counter()
                state = winutil.display_state(wait_s=2.0)
                took = time.perf_counter() - started
            for thread in api.threads:
                thread.join(5)
            self.assertEqual((state["lid"], state["console_display"], state["monitor_power"]), ("closed", "on", "on"),
                             options)
            self.assertLess(took, 1.0, "it stops waiting once every value is in")
            self.assertIs(state["shown"], False)
            self.assertEqual(state["monitors"], [{"technology": "internal", "internal": True, "name": None,
                                                  "width": 2560, "height": 1600, "refresh_hz": 165.0}])
            self.assertEqual(state["reasons"], {})
            self.assertEqual(sorted(api.unregistered), sorted(api.registered))
            self.assertEqual(len(api.registered), 3)
            self.assertEqual(winutil._power_listeners, {})

    def test_a_desktop_sends_no_lid_value(self):
        api = StandInPowrprof({GUIDS["console_display"]: 1, GUIDS["monitor_power"]: 1})
        displays = StandInDisplayConfig([(5, 5, 3840, 2160, 60000, 1001, "Screen")])
        with mock.patch.object(winutil, "_powrprof", return_value=api), \
                mock.patch.object(winutil, "_displayconfig", return_value=displays):
            started = time.perf_counter()
            state = winutil.display_state(wait_s=0.2)
        self.assertLess(time.perf_counter() - started, 1.0)
        self.assertIsNone(state["lid"])
        self.assertIn("a desktop has no lid switch", state["reasons"]["lid"])
        self.assertIs(state["shown"], True)
        self.assertEqual(state["monitors"][0], {"technology": "hdmi", "internal": False, "name": "Screen",
                                                "width": 3840, "height": 2160, "refresh_hz": 59.94})
        self.assertEqual(sorted(api.unregistered), sorted(api.registered))

    def test_failing_power_notifications_never_raise(self):
        displays = StandInDisplayConfig([(0x80000000, 0x80000000, 2560, 1600, 165, 1, "")])
        cases = ((mock.patch.object(winutil, "_powrprof", side_effect=OSError("powrprof.dll is missing")),
                  "not available"),
                 (mock.patch.object(winutil, "_powrprof", return_value=StandInPowrprof(code=87)), "error 87"),
                 (mock.patch.object(winutil, "_powrprof", return_value=StandInPowrprof(
                     raises=ctypes.ArgumentError("bad argument"))), "ArgumentError"),
                 (mock.patch.object(winutil, "_power_settings", side_effect=RuntimeError("broken")),
                  "the power notifications failed: RuntimeError: broken"))
        for patch, words in cases:
            with patch, mock.patch.object(winutil, "_displayconfig", return_value=displays):
                state = winutil.display_state(wait_s=0.2)
            for field in ("lid", "console_display", "monitor_power"):
                self.assertIsNone(state[field], words)
                self.assertIn(words, state["reasons"][field])
            self.assertIsNone(state["shown"], words)
            self.assertEqual(len(state["monitors"]), 1)
            self.assertEqual(winutil._power_listeners, {})

    def test_failing_display_queries_never_raise(self):
        api = StandInPowrprof({GUIDS["lid"]: 0, GUIDS["console_display"]: 1, GUIDS["monitor_power"]: 1})
        cases = ((StandInDisplayConfig([], sizes_code=5), "GetDisplayConfigBufferSizes returned error 5"),
                 (StandInDisplayConfig([(5, 5, 1, 1, 60, 1, "")], query_codes=(87,)),
                  "QueryDisplayConfig returned error 87"),
                 (StandInDisplayConfig([(5, 5, 1, 1, 60, 1, "")], query_raises=OSError("gone")), "OSError: gone"))
        for displays, words in cases:
            with mock.patch.object(winutil, "_powrprof", return_value=api), \
                    mock.patch.object(winutil, "_displayconfig", return_value=displays):
                state = winutil.display_state(wait_s=0.2)
            self.assertIsNone(state["monitors"], words)
            self.assertIn(words, state["reasons"]["monitors"])
            self.assertIsNone(state["shown"], "a closed lid with unreadable displays cannot be told")
            self.assertEqual(state["lid"], "closed")
        with mock.patch.object(winutil, "_powrprof", return_value=api), \
                mock.patch.object(winutil, "_displayconfig", side_effect=OSError("user32 broken")):
            self.assertIn("user32 broken", winutil.display_state(wait_s=0.2)["reasons"]["monitors"])
        with mock.patch.object(winutil, "_powrprof", return_value=api), \
                mock.patch.object(winutil.display, "make_state", side_effect=ValueError("bad rules")):
            state = winutil.display_state(wait_s=0.2)
        self.assertIsNone(state["shown"])
        self.assertIn("could not be judged: ValueError: bad rules", state["shown_reason"])

    def test_target_names_and_a_changing_configuration(self):
        api = StandInPowrprof({GUIDS["lid"]: 0, GUIDS["console_display"]: 1, GUIDS["monitor_power"]: 1})
        # The target name call fails for the first display: its technology comes from the path. The first
        # query finds the buffers too small (the configuration changed in between) and is asked again.
        displays = StandInDisplayConfig([(11, None, 2560, 1600, 165, 1, ""), (10, 10, 3840, 2160, 120, 1, "Desk")],
                                        query_codes=(122, 0))
        with mock.patch.object(winutil, "_powrprof", return_value=api), \
                mock.patch.object(winutil, "_displayconfig", return_value=displays):
            state = winutil.display_state(wait_s=0.2)
        self.assertEqual([(m["technology"], m["internal"], m["name"]) for m in state["monitors"]],
                         [("displayport_embedded", True, None), ("displayport_external", False, "Desk")])
        self.assertIs(state["shown"], True)
        self.assertIn("the picture goes to the external display", state["shown_reason"])


if __name__ == "__main__":
    unittest.main()
