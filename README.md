# TIS Camera Capture Controller

A Python tool that controls an **The Imaging Source (TIS)** camera (e.g. `DMK 37BUX287`) through a **file-based command queue**. Drop a JSON file into `<shared-root>/Camera/commands/` to trigger a capture, allowing loosely coupled integration from external processes (a GUI, a program in another language, a batch script, etc.).

It calls `tisgrabber_x64.dll` via `ctypes`, collects frames in a ring buffer, and saves them as PNG files.

## Features

- Opens the device once at startup and reuses a single grabber for the whole run (avoids the device-lock problems caused by repeatedly opening/closing it)
- Watches the `commands/` folder; runs a capture when a JSON command appears, then returns to standby
- Captures with fixed exposure, gain, resolution, and frame rate
- Writes the current state to `status.json` so external processes can monitor progress
- Automatically routes commands to `done/` (success) or `error/` (failure)

## Requirements

- Windows (uses the DirectShow-based `tisgrabber`)
- Python 3.x
- The Imaging Source camera driver (IC Imaging Control / device driver)
- `tisgrabber_x64.dll` and `TIS_UDSHL11_x64.dll` (from the TIS SDK; **not** included in this repository), with a matching 64-bit Python installation

### Python packages

```bash
pip install opencv-python numpy
```

`ctypes` is part of the standard library.

## Project layout

```
.
├── main.py            # Command-watching loop (entry point)
├── cameraControl.py   # Camera control (CameraSession class)
├── tisgrabber.py      # ctypes wrapper for tisgrabber_x64.dll (provided by TIS)
├── cameraControl/
│   └── main.py         # Compatibility launcher for root-level main.py
├── tisgrabber_x64.dll  # TIS DLL (place it yourself)
└── TIS_UDSHL11_x64.dll # TIS dependency (place it yourself)
```

This directory is the Git repository root and contains the maintained source. `cameraControl/main.py` only forwards legacy launches to the root-level entry point.

Runtime data lives separately under the shared root:

```text
<shared-root>/Camera/
├── commands/          # Input JSON commands
├── processing/        # Commands currently being processed
├── done/              # Successfully completed commands
├── error/             # Failed or interrupted commands
├── recordings/        # PNGs and capture.json metadata, grouped by command ID
├── status.json        # Current state
├── cameraControl.log  # Rotating service log
└── cameraControl.lock # Prevents simultaneous service instances
```

These runtime directories are created automatically when `main.py` starts. See Configuration for the shared-root location.

## Setup

1. Clone or download this repository
2. Copy `tisgrabber_x64.dll` and `TIS_UDSHL11_x64.dll` from the TIS SDK into the same folder as the root-level `main.py`
3. Connect the camera and make sure the TIS driver is installed
4. Install the dependencies

```bash
pip install opencv-python numpy
```

## Usage

```bash
python main.py
```

When idle, it prints `standby...` and watches `<shared-root>/Camera/commands/`. To capture, publish a JSON command there. Write to a temporary filename such as `001.json.tmp`, then rename it to `001.json` after writing is complete.

To check Python dependencies and SDK loading without capturing images, run `python main.py --self-test`.

### Command example

`<shared-root>/Camera/commands/001.json`:

```json
{
  "id": "001",
  "type": "record"
}
```

| type | Behavior |
| --- | --- |
| `record` | Captures `bufferSize` frames and saves `bufferSize - 1` numbered PNGs, leaving one ring-buffer slot unused |
| `stop` | Interrupts an active capture or image-saving operation; acknowledges the command when idle. The service keeps running |
| `shutdown` | Exits the program when the command reaches the queue processor; does not interrupt an active recording |

You can also stop the program safely with `Ctrl+C` (the grabber is released on exit).

### Checking state (`<shared-root>/Camera/status.json`)

```json
{
  "state": "idle",
  "is_recording": false,
  "current_command_id": null,
  "last_completed_command_id": "001",
  "last_error": null,
  "updated_at": "2026-06-11T14:27:37"
}
```

`state` is one of `idle`, `recording`, `stopped`, or `error`.

## Configuration

The shared root is selected in this order:

1. The `ESI_SUITE_ROOT` environment variable.
2. The first nonempty, non-comment line of `shared-root.txt` beside the root-level `main.py` (or the packaged executable).
3. `%PUBLIC%\Documents\ESIControlSuite` by default, normally `C:\Users\Public\Documents\ESIControlSuite`.

Relative configured paths are resolved from the application directory. The service uses the `Camera` subdirectory of this root. Point command producers at the same location; legacy queue folders inside the repository are not read. Local configuration, vendor DLLs, and runtime data are excluded from Git.

Capture parameters can be changed at the top of `cameraControl.py`.

```python
cameraName    = "DMK 37BUX287"   # Camera name (as shown in IC Imaging Control)
videoFormat   = "Y800 (640x480)" # Video format
fps           = 100.0            # Frame rate
exposureTime  = 1e-5             # Exposure time [seconds]
gainValue     = 15.0             # Gain
bufferSize    = 200              # Ring buffer size (frames per capture)
```

### Optional retry and local fallback (`camera-retry.json`) — 撮り直しと退避（任意）

Without this file the service behaves exactly as before: one attempt per `record` command, and a failure moves the command to `error/`.
このファイルがなければ今と同じ動き（1 回だけ撮り、失敗はその命令を `error/` へ）。

Place `camera-retry.json` beside `main.py` (or the packaged executable):

```json
{
  "retryCount": 2,
  "retryDelaySec": 2.0,
  "fallbackDir": "D:/CameraBackup"
}
```

- `retryCount`：記録が例外で失敗したとき（保存先に書けない、カメラが使用中・応答しないなど）、カメラを開き直して撮り直す回数（既定 0）。
- `retryDelaySec`：撮り直す前に待つ時間 [s]（既定 2）。
- `fallbackDir`：それでも失敗したら、このフォルダーに 1 回撮る（既定 なし）。
- すべて失敗したときだけ、今と同じく `error/` に移し、`status.json` を `error` にする。`stop` 命令による中断は撮り直さない。
- 有効なときは、保存した場所と試した回数を `done/<command-id>.result.json`、`capture.json` の `save`、`status.json` の `recording_directory`（退避先なら絶対パス）に書く。
- 失敗した試みの `.partial` フォルダーは調査用に残る。

## Tests — 機器なしの確認用テスト

```
python -m unittest discover -s tests -v
```

カメラ（`cameraControl`）と DLL（`tisgrabber`）を偽物に差し替え、共有フォルダーは一時フォルダーに作って `main.main()` を動かす。
カメラ・OpenCV・TIS SDK は不要。設定ファイルがないときは今と同じ動き（成功は `done/`、失敗は 1 回で `error/`）であること、
撮り直し・退避・すべて失敗のときの `error/`・`stop` で撮り直さないこと・設定の読み込みを確かめる。

## How it works

1. On startup the device is opened and exposure, gain, and format are configured. The callback and ring buffer are also registered once.
2. It enters a standby loop that watches `<shared-root>/Camera/commands/*.json`.
3. When a command is detected it is moved to `processing/`. For `record`, live mode starts and `bufferSize` frames are collected into the ring buffer.
4. When capture finishes, live mode stops and `bufferSize - 1` images are saved as numbered PNGs (`0000.png`, ...) in `recordings/<command-id>.partial/`.
5. On success, `capture.json` metadata is written, the recording directory is renamed to `recordings/<command-id>/`, and the command moves to `done/`. Names are sanitized and a timestamp is added on collisions. Failed or interrupted recording commands move to `error/`; incomplete `.partial` directories remain for diagnosis. A `stop` command that interrupted recording moves to `done/`.
6. It returns to standby and waits for the next command.

## Notes / Troubleshooting

- The `IC_SetContinuousMode` argument in `tisgrabber.dll` has its `0`/`1` swapped; this code passes `0` to mean "continuous mode ON".
- `IC_ReleaseGrabber` takes a `HGRABBER**`, so the handle must be passed with `ctypes.byref(...)`.
- Check `state` and `last_error` in `<shared-root>/Camera/status.json`, and inspect `cameraControl.log` in the same directory. Frame acquisition has a timeout; the service reports camera failures and can retry camera initialization on the next recording command.
- Commands left in the shared `Camera/commands/` queue are processed on startup. Commands in `done/` are archived and are not reprocessed. Files left in `processing/` after an interrupted run are moved to `error/` on startup.


`tisgrabber.py` and `tisgrabber_x64.dll` are provided by The Imaging Source; follow their respective distribution terms.
