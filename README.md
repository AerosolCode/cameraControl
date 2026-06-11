# TIS Camera Capture Controller

A Python tool that controls an **The Imaging Source (TIS)** camera (e.g. `DMK 37BUX287`) through a **file-based command queue**. Just drop a JSON file into the `commands/` folder to trigger a capture, allowing loosely coupled integration from external processes (a GUI, a program in another language, a batch script, etc.).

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
- `tisgrabber_x64.dll` (shipped with the TIS SDK; **not** included in this repository)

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
├── tisgrabber_x64.dll # TIS DLL (place it yourself)
├── commands/          # Input folder where capture commands (*.json) are placed
├── processing/        # Commands currently being processed
├── done/              # Successfully completed commands
├── error/             # Failed commands
└── status.json        # Current state (auto-generated)
```

Folders such as `commands` are created automatically when `main.py` starts. Captured PNGs are moved together into a folder named `YYYYMMDD_HHMMSS`.

## Setup

1. Clone or download this repository
2. Copy `tisgrabber_x64.dll` from the TIS SDK into the same folder as `main.py`
3. Connect the camera and make sure the TIS driver is installed
4. Install the dependencies

```bash
pip install opencv-python numpy
```

## Usage

```bash
python main.py
```

On startup it prints `standby...` and enters a standby state, watching the `commands/` folder. To capture, drop a JSON file into `commands/`.

### Command example

`commands/001.json`:

```json
{
  "id": "001",
  "type": "record"
}
```

| type | Behavior |
| --- | --- |
| `record` | Captures the configured number of frames into the ring buffer and saves them as numbered PNGs |
| `stop` | Does nothing and returns to standby |
| `shutdown` | Exits the program |

You can also stop the program safely with `Ctrl+C` (the grabber is released on exit).

### Checking state (status.json)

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

Capture parameters can be changed at the top of `cameraControl.py`.

```python
cameraName    = "DMK 37BUX287"   # Camera name (as shown in IC Imaging Control)
videoFormat   = "Y800 (640x480)" # Video format
fps           = 100.0            # Frame rate
exposureTime  = 1e-5             # Exposure time [seconds]
gainValue     = 15.0             # Gain
bufferSize    = 200              # Ring buffer size (frames per capture)
```

## How it works

1. On startup the device is opened and exposure, gain, and format are configured. The callback and ring buffer are also registered once.
2. It enters a standby loop that watches `commands/*.json`.
3. When a command is detected it is moved to `processing/`. For `record`, live mode starts and `bufferSize` frames are collected into the ring buffer.
4. When capture finishes, live mode stops and the images are saved as numbered PNGs (`0000.png`, ...).
5. The command is moved to `done/` (or `error/` on failure) and the PNGs are moved together into a timestamped folder.
6. It returns to standby and waits for the next command.

## Notes / Troubleshooting

- The `IC_SetContinuousMode` argument in `tisgrabber.dll` has its `0`/`1` swapped; this code passes `0` to mean "continuous mode ON".
- `IC_ReleaseGrabber` takes a `HGRABBER**`, so the handle must be passed with `ctypes.byref(...)`.
- If a capture never starts and the program hangs, check `state` in `status.json` (if it stays at `recording`, suspect the live/ring-buffer side; if it stays at `idle`, suspect command detection).
- Old commands left in `commands/` or `done/` can trigger unintended processing right after startup, so clean them up as needed.


`tisgrabber.py` and `tisgrabber_x64.dll` are provided by The Imaging Source; follow their respective distribution terms.
