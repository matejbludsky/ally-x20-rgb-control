import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import hidraw_backend
import main


class ColorAndMappingTests(unittest.TestCase):
    def test_decky_manifest_enables_indexed_api_calls(self):
        manifest = json.loads(
            (Path(__file__).resolve().parents[1] / "plugin.json").read_text(
                encoding="utf-8"
            )
        )
        self.assertGreaterEqual(manifest["api_version"], 1)
        self.assertEqual(manifest["name"], "Ally X20 RGB Control")

    def test_four_lamps_use_identity_mapping(self):
        report = main.build_update_report(
            4, ["#010203", "#111213", "#212223", "#313233"]
        )

        self.assertEqual(len(report), 27)
        self.assertEqual(report[:3], b"\x04\x04\x01")
        self.assertEqual(
            report[3:11], b"\x00\x00\x01\x00\x02\x00\x03\x00"
        )
        self.assertEqual(
            report[11:],
            b"\x01\x02\x03\xff"
            b"\x11\x12\x13\xff"
            b"\x21\x22\x23\xff"
            b"\x31\x32\x33\xff",
        )

    def test_eight_lamps_use_verified_zone_pairs(self):
        report = main.build_update_report(
            8, ["#010203", "#111213", "#212223", "#313233"]
        )

        self.assertEqual(len(report), 51)
        self.assertEqual(report[:3], b"\x04\x08\x01")
        self.assertEqual(
            report[3:19],
            b"\x00\x00\x01\x00\x02\x00\x03\x00"
            b"\x04\x00\x05\x00\x06\x00\x07\x00",
        )
        self.assertEqual(
            report[19:],
            b"\x01\x02\x03\xff"  # lamp 0: left bottom
            b"\x11\x12\x13\xff"  # lamp 1: left top
            b"\x11\x12\x13\xff"  # lamp 2: left top
            b"\x01\x02\x03\xff"  # lamp 3: left bottom
            b"\x31\x32\x33\xff"  # lamp 4: right bottom
            b"\x21\x22\x23\xff"  # lamp 5: right top
            b"\x21\x22\x23\xff"  # lamp 6: right top
            b"\x31\x32\x33\xff",  # lamp 7: right bottom
        )

    def test_colors_are_strictly_validated_and_normalized(self):
        self.assertEqual(main.normalize_hex_color(" #ab12ef "), "#AB12EF")
        for value in ("#FFF", "FF0000", "#GG0000", 123, None):
            with self.subTest(value=value):
                with self.assertRaises(main.InvalidColorError):
                    main.normalize_hex_color(value)

    def test_unknown_lamp_count_is_rejected(self):
        for lamp_count in (0, 1, 5, 16):
            with self.subTest(lamp_count=lamp_count):
                with self.assertRaises(main.UnsupportedLampCountError):
                    main.build_update_report(lamp_count, ["#000000"] * 4)

    def test_effects_respect_brightness_and_generate_distinct_colors(self):
        solid = main.colors_for_effect(
            {
                **main.DEFAULT_SETTINGS,
                "zones": ["#FF0000"] * 4,
                "color": "#FF0000",
                "brightness": 33,
            }
        )
        self.assertEqual(solid, ["#540000"] * 4)

        rainbow = main.colors_for_effect(
            {**main.DEFAULT_SETTINGS, "mode": "rainbow", "brightness": 100},
            elapsed=1,
        )
        self.assertEqual(len(set(rainbow)), 4)
        self.assertTrue(all(color != "#000000" for color in rainbow))

    def test_simple_effects_use_continuous_brightness(self):
        dark = main.colors_for_effect(
            {**main.DEFAULT_SETTINGS, "mode": "off"}
        )
        self.assertEqual(dark, ["#000000"] * 4)

        pulse = main.colors_for_effect(
            {**main.DEFAULT_SETTINGS, "mode": "pulse"}, elapsed=0.5
        )
        flash = main.colors_for_effect(
            {**main.DEFAULT_SETTINGS, "mode": "flash"}, elapsed=0.5
        )
        circle = main.colors_for_effect(
            {**main.DEFAULT_SETTINGS, "mode": "circle"}, elapsed=1
        )
        self.assertTrue(all(color != "#000000" for color in pulse))
        self.assertTrue(all(color != "#000000" for color in flash))
        self.assertGreater(len(set(circle)), 1)

        circle_later = main.colors_for_effect(
            {**main.DEFAULT_SETTINGS, "mode": "circle"}, elapsed=1.05
        )
        before = [main._hex_to_rgb(color) for color in circle]
        after = [main._hex_to_rgb(color) for color in circle_later]
        self.assertTrue(
            all(
                abs(a - b) <= 24
                for first, second in zip(before, after)
                for a, b in zip(first, second)
            )
        )

        with self.assertRaises(ValueError):
            main.normalize_settings({**main.DEFAULT_SETTINGS, "mode": "unknown"})
        with self.assertRaises(ValueError):
            main.normalize_settings({**main.DEFAULT_SETTINGS, "brightness": 101})
        with self.assertRaises(ValueError):
            main.normalize_settings({**main.DEFAULT_SETTINGS, "speed": -1})

    def test_speed_changes_effect_cycle_duration(self):
        self.assertEqual(main.EFFECT_FRAME_RATE, 60)
        self.assertGreater(
            main.effect_cycle_seconds("flash", 0),
            main.effect_cycle_seconds("flash", 100),
        )
        self.assertGreater(
            main.effect_cycle_seconds("circle", 25),
            main.effect_cycle_seconds("circle", 75),
        )

    def test_effect_loop_reuses_one_open_lamp_session(self):
        class State:
            active_settings = main.normalize_settings(
                {**main.DEFAULT_SETTINGS, "mode": "rainbow"}
            )
            lock = asyncio.Lock()
            last_status = ""
            last_error = ""

        device = mock.Mock()
        writes = []

        async def run() -> None:
            with mock.patch.object(
                main,
                "open_lamparray_session",
                return_value=(device, 8, {"path": b"/test"}),
            ) as open_session, mock.patch.object(
                main,
                "write_colors_to_session",
                side_effect=lambda *args: writes.append(args)
                or {"lamp_count": 8, "endpoint": "test", "enabled": True},
            ):
                task = asyncio.create_task(main.run_effect_loop(State))
                await asyncio.sleep(0.08)
                task.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await task
                open_session.assert_called_once_with()

        asyncio.run(run())
        self.assertGreaterEqual(len(writes), 2)
        device.close.assert_called_once_with()

    def test_legacy_zone_settings_migrate_to_simple_color(self):
        migrated = main.normalize_settings(
            {"enabled": True, "zones": ["#123456", "#ABCDEF", "#111111", "#222222"]}
        )
        self.assertEqual(migrated["color"], "#123456")
        self.assertEqual(migrated["zones"], ["#123456"] * 4)

    def test_color_is_strictly_validated(self):
        with self.assertRaises(ValueError):
            main.normalize_settings({"color": "red"})


class DeviceProtocolTests(unittest.TestCase):
    class FakeDevice:
        def __init__(self, lamp_count=8):
            self.lamp_count = lamp_count
            self.reports = []

        def get_feature_report(self, report_id, size):
            return [
                report_id,
                self.lamp_count & 0xFF,
                self.lamp_count >> 8,
            ] + [0] * (size - 3)

        def send_feature_report(self, report):
            self.reports.append(bytes(report))
            return len(report)

        def close(self):
            pass

    def test_attributes_report_yields_lamp_count(self):
        self.assertEqual(
            main.read_lamp_count(self.FakeDevice(lamp_count=8)), 8
        )

    def test_unknown_device_lamp_count_is_rejected_during_read(self):
        with self.assertRaises(main.UnsupportedLampCountError):
            main.read_lamp_count(self.FakeDevice(lamp_count=6))

    def test_standard_library_backend_accepts_both_usage_pages(self):
        self.assertTrue(
            hidraw_backend.descriptor_matches_lamparray(
                b"\x06\x59\xff\x09\x01\xa1\x01"
            )
        )
        self.assertTrue(
            hidraw_backend.descriptor_matches_lamparray(
                b"\x06\x59\x00\x09\x01\xa1\x01"
            )
        )
        self.assertFalse(
            hidraw_backend.descriptor_matches_lamparray(
                b"\x05\x01\x09\x02\xa1\x01"
            )
        )

    def test_endpoint_filter_matches_only_verified_hid_target(self):
        valid = {
            "vendor_id": 0x0B05,
            "product_id": 0x1B4C,
            "interface_number": 0,
            "usage_page": 0xFF59,
            "usage": 1,
        }
        self.assertTrue(main.endpoint_matches(valid))
        self.assertFalse(
            main.endpoint_matches({**valid, "usage_page": 0xFF00})
        )
        self.assertFalse(main.endpoint_matches({**valid, "usage": 2}))

    def test_apply_claims_control_then_sends_exact_update(self):
        device = self.FakeDevice(lamp_count=8)
        endpoint = {
            "vendor_id": 0x0B05,
            "product_id": 0x1B4C,
            "interface_number": 0,
            "usage_page": 0xFF59,
            "usage": 1,
            "path": b"/test/hidraw",
        }

        class FakeDeviceType:
            def __init__(self, path):
                self.__dict__["delegate"] = device

            def __getattr__(self, name):
                return getattr(self.__dict__["delegate"], name)

        class FakeHid:
            Device = FakeDeviceType

            @staticmethod
            def enumerate(vendor_id, product_id):
                return [endpoint]

        result = main.apply_colors(["#FF00FF"] * 4, hid_module=FakeHid)

        self.assertEqual(result["lamp_count"], 8)
        self.assertEqual(device.reports[0], b"\x06\x00")
        self.assertEqual(len(device.reports[1]), 51)
        self.assertEqual(device.reports[1][0:3], b"\x04\x08\x01")

    def test_decky_class_style_lifecycle_restores_settings(self):
        with tempfile.TemporaryDirectory() as directory:
            store = main.SettingsStore(Path(directory))
            store.save(main.DEFAULT_SETTINGS)
            original_store = main.Plugin.store
            try:
                main.Plugin.store = store
                with mock.patch.object(
                    main,
                    "apply_colors",
                    return_value={
                        "lamp_count": 8,
                        "endpoint": "0B05:1B4C interface 0",
                        "enabled": True,
                    },
                ) as apply:
                    asyncio.run(main.Plugin._main(main.Plugin))
            finally:
                main.Plugin.store = original_store

        apply.assert_called_once_with(["#FF00FF"] * 4, True)


if __name__ == "__main__":
    unittest.main()
