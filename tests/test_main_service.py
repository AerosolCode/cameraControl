"""機器なしの確認用テスト（カメラ・DLL・OpenCV なし）。

実行（リポジトリのフォルダーで）:
    python -m unittest discover -s tests -v

cameraControl（カメラ）と tisgrabber（DLL）を偽物に差し替え、共有フォルダーは一時フォルダーに作る。
main.main() をそのまま動かし、命令ファイル → done/ error/ ・recordings ・status.json を確かめる。
"""

import ctypes
import importlib
import json
import os
import shutil
import sys
import tempfile
import types
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]


class FakeSession:
    """record の結果を PLAN の順に返す偽のカメラ。"""

    PLAN = []          # "ok" / "busy" / "unwritable_primary" / "stop"
    opened = 0
    closed = 0
    record_dirs = []

    def __init__(self, ic):
        FakeSession.opened += 1

    def record(self, output_dir, stop_requested=None):
        output_dir = Path(output_dir)
        FakeSession.record_dirs.append(output_dir)
        step = FakeSession.PLAN.pop(0) if FakeSession.PLAN else "ok"
        if step == "busy":
            raise RuntimeError("Camera is busy")
        if step == "stop":
            raise InterruptedError("Camera recording stopped by command")
        if step == "unwritable_primary" and "recordings" in output_dir.parts:
            raise PermissionError(f"Access is denied: {output_dir}")
        output_dir.mkdir(parents=True, exist_ok=False)
        (output_dir / "000000.png").write_bytes(b"png")
        return 1

    def close(self):
        FakeSession.closed += 1


def install_fakes():
    fake_cam = types.ModuleType("cameraControl")
    fake_cam.CameraSession = FakeSession
    fake_cam.cameraName = "FAKE"
    fake_cam.videoFormat = "Y800 (640x480)"
    fake_cam.fps = 100.0
    fake_cam.exposureTime = 1e-5
    fake_cam.gainValue = 15.0
    fake_cam.cv2 = types.SimpleNamespace(__version__="fake")
    fake_cam.np = types.SimpleNamespace(__version__="fake")
    sys.modules["cameraControl"] = fake_cam

    fake_tis = types.ModuleType("tisgrabber")
    fake_tis.IC_SUCCESS = 1
    fake_tis.declareFunctions = lambda ic: None
    sys.modules["tisgrabber"] = fake_tis


class FakeIc:
    def IC_InitLibrary(self, _):
        return 1

    def IC_CloseLibrary(self):
        pass


class ServiceTestBase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="camtest_"))
        self.root = self.tmp / "shared"
        self.app_dir = self.tmp / "app"
        self.app_dir.mkdir()
        os.environ["ESI_SUITE_ROOT"] = str(self.root)
        install_fakes()
        if str(REPO) not in sys.path:
            sys.path.insert(0, str(REPO))
        sys.modules.pop("main", None)
        sys.modules.pop("record_retry", None)
        self.main = importlib.import_module("main")
        self.main.APP_DIR = self.app_dir
        self.main.time.sleep = lambda s: None  # 待ち時間をなくす
        self._orig_loader = ctypes.cdll.LoadLibrary
        ctypes.cdll.LoadLibrary = lambda path: FakeIc()
        FakeSession.PLAN = []
        FakeSession.opened = 0
        FakeSession.closed = 0
        FakeSession.record_dirs = []

    def tearDown(self):
        ctypes.cdll.LoadLibrary = self._orig_loader
        import time as _time
        importlib.reload(_time)
        for h in list(self.main.LOGGER.handlers):
            self.main.LOGGER.removeHandler(h)
            h.close()
        os.environ.pop("ESI_SUITE_ROOT", None)
        shutil.rmtree(self.tmp, ignore_errors=True)

    # ---- helpers ----
    def settings(self, **values):
        (self.app_dir / "camera-retry.json").write_text(json.dumps(values), encoding="utf-8")

    def run_service(self, plan):
        FakeSession.PLAN = list(plan)
        commands = self.root / "Camera" / "commands"
        commands.mkdir(parents=True, exist_ok=True)
        (commands / "a_rec.json").write_text(json.dumps({"id": "a_rec", "type": "record"}), encoding="utf-8")
        (commands / "z_end.json").write_text(json.dumps({"id": "z_end", "type": "shutdown"}), encoding="utf-8")
        statuses = []
        original = self.main.write_status

        def spy(state, *args, **kwargs):
            statuses.append(dict(state=state, **kwargs))
            return original(state, *args, **kwargs)

        self.main.write_status = spy
        self.main.main()
        return statuses

    def cam(self, *parts):
        return self.root.joinpath("Camera", *parts)


class LegacyBehaviorTests(ServiceTestBase):
    def test_設定ファイルがなければ今と同じ_成功(self):
        self.run_service(["ok"])
        self.assertTrue(self.cam("done", "a_rec.json").exists())
        self.assertTrue(self.cam("recordings", "a_rec", "000000.png").exists())
        capture = json.loads(self.cam("recordings", "a_rec", "capture.json").read_text(encoding="utf-8"))
        self.assertNotIn("save", capture, "新しい項目は入らない")
        self.assertFalse(self.cam("done", "a_rec.result.json").exists(), "結果ファイルは作らない")
        self.assertEqual(FakeSession.opened, 1)

    def test_設定ファイルがなければ今と同じ_失敗は1回でerror(self):
        statuses = self.run_service(["busy", "ok"])
        self.assertTrue(self.cam("error", "a_rec.json").exists())
        self.assertEqual(len(FakeSession.record_dirs), 1, "撮り直さない")
        errors = [s for s in statuses if s["state"] == "error"]
        self.assertTrue(errors and "Camera is busy" in errors[-1]["last_error"])


class RetryTests(ServiceTestBase):
    def test_開き直して撮り直す(self):
        self.settings(retryCount=2, retryDelaySec=0)
        statuses = self.run_service(["busy", "busy", "ok"])
        self.assertTrue(self.cam("done", "a_rec.json").exists())
        self.assertEqual(FakeSession.opened, 3, "失敗のたびに開き直す")
        result = json.loads(self.cam("done", "a_rec.result.json").read_text(encoding="utf-8"))
        self.assertEqual(result["attempt_count"], 3)
        self.assertFalse(result["fallback"])
        self.assertTrue(Path(result["saved_to"]).exists(), "保存先が結果に書かれている")
        capture = json.loads((Path(result["saved_to"]) / "capture.json").read_text(encoding="utf-8"))
        self.assertEqual(capture["save"]["attempt_count"], 3)
        idle = [s for s in statuses if s["state"] == "idle" and "recording_directory" in s][-1]
        self.assertTrue(idle["recording_directory"].startswith("recordings"))

    def test_書けなければ手元のフォルダーへ退避(self):
        fallback = self.tmp / "backup"
        self.settings(retryCount=1, retryDelaySec=0, fallbackDir=str(fallback))
        statuses = self.run_service(["unwritable_primary", "unwritable_primary", "unwritable_primary"])
        self.assertTrue(self.cam("done", "a_rec.json").exists())
        self.assertTrue((fallback / "a_rec" / "000000.png").exists())
        result = json.loads(self.cam("done", "a_rec.result.json").read_text(encoding="utf-8"))
        self.assertTrue(result["fallback"])
        self.assertEqual(Path(result["saved_to"]), fallback / "a_rec")
        idle = [s for s in statuses if s["state"] == "idle" and "recording_directory" in s][-1]
        self.assertEqual(Path(idle["recording_directory"]), fallback / "a_rec", "status.json には絶対パス")

    def test_すべて失敗したときだけerror(self):
        self.settings(retryCount=1, retryDelaySec=0, fallbackDir=str(self.tmp / "backup"))
        statuses = self.run_service(["busy", "busy", "busy"])
        self.assertTrue(self.cam("error", "a_rec.json").exists())
        self.assertEqual(len(FakeSession.record_dirs), 3, "通常の保存先 2 回＋退避先 1 回")
        errors = [s for s in statuses if s["state"] == "error"]
        self.assertIn("All 3 recording attempts failed", errors[-1]["last_error"])

    def test_stop命令の中断は撮り直さない(self):
        self.settings(retryCount=3, retryDelaySec=0)
        self.run_service(["stop", "ok"])
        self.assertTrue(self.cam("error", "a_rec.json").exists())
        self.assertEqual(len(FakeSession.record_dirs), 1)


class SettingsTests(unittest.TestCase):
    def setUp(self):
        if str(REPO) not in sys.path:
            sys.path.insert(0, str(REPO))
        self.rr = importlib.import_module("record_retry")
        self.tmp = Path(tempfile.mkdtemp(prefix="camset_"))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_ファイルがない_壊れている_範囲外は無効(self):
        self.assertFalse(self.rr.load_settings(self.tmp / "none.json").enabled)
        bad = self.tmp / "bad.json"
        bad.write_text("{ not json", encoding="utf-8")
        self.assertFalse(self.rr.load_settings(bad).enabled)
        bad.write_text(json.dumps({"retryCount": -1}), encoding="utf-8")
        self.assertFalse(self.rr.load_settings(bad).enabled)

    def test_読める設定(self):
        p = self.tmp / "ok.json"
        p.write_text(json.dumps({"retryCount": 2, "fallbackDir": "D:/backup"}), encoding="utf-8")
        s = self.rr.load_settings(p)
        self.assertTrue(s.enabled)
        self.assertEqual(s.retry_count, 2)
        self.assertEqual(s.retry_delay_sec, 2.0)


if __name__ == "__main__":
    unittest.main()
