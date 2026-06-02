import os
import json
import time
import shutil
from pathlib import Path
from datetime import datetime
import glob
import cameraControl




def main():
    BASE = Path("./")
    COMMANDS = BASE / "commands"
    PROCESSING = BASE / "processing"
    DONE = BASE / "done"
    ERROR = BASE / "error"
    STATUS = BASE / "status.json"

    def write_status(state, is_recording=False, current_command_id=None,
                 last_completed_command_id=None, last_error=None):
        tmp = STATUS.with_suffix(".tmp")
        data = {
            "state": state,
            "is_recording": is_recording,
            "current_command_id": current_command_id,
            "last_completed_command_id": last_completed_command_id,
            "last_error": last_error,
            "updated_at": datetime.now().isoformat(timespec="seconds")
        }
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        os.replace(tmp, STATUS)

    def process_command(cmd_path: Path, ic):
        with open(cmd_path, "r", encoding="utf-8") as f:
            cmd = json.load(f)

        cmd_id = cmd["id"]
        cmd_type = cmd["type"]

        if cmd_type == "record":

            write_status("recording", True, current_command_id=cmd_id)

            saver = cameraControl.cameraControl(ic)
            saver.saveImages()

            write_status("idle", False, current_command_id=None,
                        last_completed_command_id=cmd_id)


        elif cmd_type == "stop":
            write_status("stopped", False, current_command_id=cmd_id,
                        last_completed_command_id=cmd_id)
            return "stop"

        else:
            raise ValueError(f"Unknown command type: {cmd_type}")

        return "ok"


    import ctypes 
    import tisgrabber as tis
    ic = ctypes.cdll.LoadLibrary("./tisgrabber_x64.dll")
    tis.declareFunctions(ic)

    #ICImagingControlクラスライブラリを初期化します。
    #この関数は、このライブラリの他の関数が呼び出される前に1回だけ呼び出す必要があります。
    ic.IC_InitLibrary(0)

    write_status("idle")
    live = cameraControl.cameraLive(ic)

    while True:
        files = sorted(COMMANDS.glob("*.json"))
        if not files:
            time.sleep(0.5)
            continue

        live.closeCamera()

        src = files[0]
        dst = PROCESSING / src.name

        try:
            os.replace(src, dst)
        except FileNotFoundError:
            continue

        try:
            result = process_command(dst, ic)
            shutil.move(str(dst), str(DONE / dst.name))
            if result == "stop":
                break
        except Exception as e:
            write_status("error", False, current_command_id=None, last_error=str(e))
            shutil.move(str(dst), str(ERROR / dst.name))


        # 今の時間でフォルダ名作成（例: 20260421_153012）
        folder_name = datetime.now().strftime("%Y%m%d_%H%M%S")

        # フォルダ作成
        os.makedirs(folder_name, exist_ok=True)

        # PNGファイル取得
        files = glob.glob("*.png")

        # 移動
        for f in files:
            shutil.move(f, os.path.join(folder_name, f))

        print(f"{len(files)} files moved to {folder_name}")

        time.sleep(1)
        live = cameraControl.cameraLive(ic)

if __name__ == "__main__":
    main()
