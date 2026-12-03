"""File-queue service for electrospray camera acquisition."""

import ctypes
import json
import logging
import msvcrt
import os
import re
import sys
import time
import traceback
from datetime import datetime
from logging.handlers import RotatingFileHandler
from pathlib import Path

import cameraControl
import record_retry
import tisgrabber as tis


if getattr(sys, "frozen", False):
    APP_DIR = Path(sys.executable).resolve().parent
    BUNDLE_DIR = Path(getattr(sys, "_MEIPASS", APP_DIR)).resolve()
else:
    APP_DIR = Path(__file__).resolve().parent
    BUNDLE_DIR = APP_DIR


def resolve_shared_root():
    configured = os.environ.get("ESI_SUITE_ROOT", "").strip()
    if not configured:
        sidecar = APP_DIR / "shared-root.txt"
        if sidecar.exists():
            configured = next(
                (
                    line.strip()
                    for line in sidecar.read_text(encoding="utf-8").splitlines()
                    if line.strip() and not line.lstrip().startswith("#")
                ),
                "",
            )
    if not configured:
        public_dir = Path(os.environ.get("PUBLIC", Path.home().parent / "Public"))
        return (public_dir / "Documents" / "ESIControlSuite").resolve()

    configured = os.path.expandvars(configured.strip().strip('"'))
    path = Path(configured).expanduser()
    if not path.is_absolute():
        path = APP_DIR / path
    return path.resolve()


SHARED_ROOT = resolve_shared_root()
DATA_DIR = SHARED_ROOT / "Camera"
COMMANDS = DATA_DIR / "commands"
PROCESSING = DATA_DIR / "processing"
DONE = DATA_DIR / "done"
ERROR = DATA_DIR / "error"
RECORDINGS = DATA_DIR / "recordings"
STATUS = DATA_DIR / "status.json"
LOCK_FILE = DATA_DIR / "cameraControl.lock"
LOG_FILE = DATA_DIR / "cameraControl.log"
LOGGER = logging.getLogger("cameraControl")


def configure_logging():
    if LOGGER.handlers:
        return
    LOGGER.setLevel(logging.INFO)
    handler = RotatingFileHandler(
        LOG_FILE, maxBytes=5 * 1024 * 1024, backupCount=3, encoding="utf-8"
    )
    handler.setFormatter(
        logging.Formatter("%(asctime)s %(levelname)s %(message)s")
    )
    LOGGER.addHandler(handler)


def atomic_write_json(path, data):
    temp_path = path.with_name(f".{path.name}.tmp")
    with open(temp_path, "w", encoding="utf-8") as file:
        json.dump(data, file, ensure_ascii=False, indent=2)
        file.flush()
        os.fsync(file.fileno())
    os.replace(temp_path, path)


def write_status(
    state,
    is_recording=False,
    current_command_id=None,
    last_completed_command_id=None,
    last_error=None,
    **details,
):
    data = {
        "state": state,
        "is_recording": is_recording,
        "current_command_id": current_command_id,
        "last_completed_command_id": last_completed_command_id,
        "last_error": last_error,
        "updated_at": datetime.now().isoformat(timespec="seconds"),
    }
    data.update(details)
    atomic_write_json(STATUS, data)


def is_published_command(path):
    """Only consume final JSON names, never producer-side temporary files."""
    name = path.name.lower()
    return (
        path.is_file()
        and path.suffix.lower() == ".json"
        and not name.startswith(("tmp", ".", "~"))
        and not name.endswith((".tmp.json", ".partial.json"))
    )


def unique_destination(directory, filename):
    candidate = directory / filename
    if not candidate.exists():
        return candidate
    path = Path(filename)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")[:-3]
    return directory / f"{path.stem}_{stamp}{path.suffix}"


def archive_command(source, directory):
    """Archive if it still exists; a missing source must not kill the service."""
    if not source.exists():
        return None
    destination = unique_destination(directory, source.name)
    try:
        os.replace(source, destination)
    except FileNotFoundError:
        return None
    return destination


def claim_next_command():
    files = sorted(
        path for path in COMMANDS.iterdir() if is_published_command(path)
    )
    for source in files:
        destination = unique_destination(PROCESSING, source.name)
        try:
            # On Windows this fails if another service instance claimed it.
            os.rename(source, destination)
            return destination
        except (FileNotFoundError, FileExistsError, PermissionError):
            continue
    return None


def claim_command_of_type(command_type):
    """Atomically claim the oldest queued command of one control type."""
    files = sorted(
        path for path in COMMANDS.iterdir() if is_published_command(path)
    )
    for source in files:
        try:
            with open(source, "r", encoding="utf-8") as file:
                command = json.load(file)
            if not isinstance(command, dict) or command.get("type") != command_type:
                continue
        except (OSError, ValueError, json.JSONDecodeError):
            continue

        destination = unique_destination(PROCESSING, source.name)
        try:
            os.rename(source, destination)
            return destination, command
        except (FileNotFoundError, FileExistsError, PermissionError):
            continue
    return None


def safe_recording_name(command_id):
    safe = re.sub(r"[^A-Za-z0-9_.-]+", "_", str(command_id)).strip("._")
    return safe or datetime.now().strftime("record_%Y%m%d_%H%M%S_%f")


def new_recording_paths(command_id):
    """Return unused final and partial directories for one command."""
    base_name = safe_recording_name(command_id)
    final_path = RECORDINGS / base_name
    partial_path = RECORDINGS / f"{base_name}.partial"
    if final_path.exists() or partial_path.exists():
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")[:-3]
        final_path = RECORDINGS / f"{base_name}_{stamp}"
        partial_path = RECORDINGS / f"{base_name}_{stamp}.partial"
    return final_path, partial_path


def acquire_instance_lock():
    """Prevent two new service processes from controlling the same camera."""
    lock = open(LOCK_FILE, "a+b")
    lock.seek(0, os.SEEK_END)
    if lock.tell() == 0:
        lock.write(b"0")
        lock.flush()
    lock.seek(0)
    try:
        msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
    except OSError:
        lock.close()
        raise RuntimeError("Another cameraControl service is already running")
    return lock


def release_instance_lock(lock):
    if lock is None or lock.closed:
        return
    try:
        lock.seek(0)
        msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)
    finally:
        lock.close()


def run_self_test():
    """Validate bundled Python modules and camera SDK loading without capture."""
    print(f"Application directory: {APP_DIR}")
    print(f"Bundle directory: {BUNDLE_DIR}")
    print(f"Shared data root: {SHARED_ROOT}")
    print(f"OpenCV: {cameraControl.cv2.__version__}")
    print(f"NumPy: {cameraControl.np.__version__}")

    required = [BUNDLE_DIR / "tisgrabber_x64.dll", BUNDLE_DIR / "TIS_UDSHL11_x64.dll"]
    missing = [str(path) for path in required if not path.exists()]
    if missing:
        raise RuntimeError("Missing bundled SDK file(s): " + ", ".join(missing))

    dll_handle = None
    if hasattr(os, "add_dll_directory"):
        dll_handle = os.add_dll_directory(str(BUNDLE_DIR))
    ic = None
    try:
        ic = ctypes.cdll.LoadLibrary(str(required[0]))
        tis.declareFunctions(ic)
        if ic.IC_InitLibrary(0) != tis.IC_SUCCESS:
            raise RuntimeError("IC_InitLibrary failed during self-test")
        ic.IC_CloseLibrary()
        ic = None
    finally:
        if ic is not None:
            try:
                ic.IC_CloseLibrary()
            except Exception:
                pass
        if dll_handle is not None:
            dll_handle.close()

    print("SELF-TEST PASSED")


def main():
    if "--self-test" in sys.argv:
        run_self_test()
        return

    for directory in (COMMANDS, PROCESSING, DONE, ERROR, RECORDINGS):
        directory.mkdir(parents=True, exist_ok=True)
    configure_logging()
    LOGGER.info("Shared data root: %s", SHARED_ROOT)
    # Optional retry/fallback (camera-retry.json next to the app). Without the
    # file nothing changes: one attempt, and a failure goes to error/ as before.
    retry_settings = record_retry.load_settings(APP_DIR / record_retry.SETTINGS_FILE, LOGGER)
    if retry_settings.enabled:
        LOGGER.info("Recording retry/fallback enabled: %s", retry_settings)

    instance_lock = acquire_instance_lock()
    session = None
    ic = None
    dll_directory_handle = None
    last_completed_id = None

    try:
        # A file left in processing means the previous process stopped during
        # that command. Keep it for diagnosis instead of silently forgetting it.
        interrupted = [
            path for path in PROCESSING.glob("*.json") if is_published_command(path)
        ]
        for path in interrupted:
            archive_command(path, ERROR)
        if interrupted:
            LOGGER.warning(
                "Recovered %d command(s) left in processing", len(interrupted)
            )
            write_status(
                "error",
                last_error=(
                    f"Recovered {len(interrupted)} command(s) left in processing "
                    "by a previous interrupted run"
                ),
            )

        if hasattr(os, "add_dll_directory"):
            dll_directory_handle = os.add_dll_directory(str(BUNDLE_DIR))
        dll_path = BUNDLE_DIR / "tisgrabber_x64.dll"
        ic = ctypes.cdll.LoadLibrary(str(dll_path))
        tis.declareFunctions(ic)
        if ic.IC_InitLibrary(0) != tis.IC_SUCCESS:
            raise RuntimeError("IC_InitLibrary failed")

        try:
            session = cameraControl.CameraSession(ic)
            write_status("idle")
            print("standby...")
            LOGGER.info("Camera initialized; service is ready")
        except Exception as exc:
            # Keep the queue service alive. The next record command gets one
            # more camera-open attempt, which allows recovery after reconnect.
            write_status("error", last_error=f"Camera initialization failed: {exc}")
            print(f"Camera initialization failed: {exc}")
            LOGGER.exception("Camera initialization failed")
            session = None

        standby_announced = True
        while True:
            command_path = claim_next_command()
            if command_path is None:
                if not standby_announced:
                    print("standby...")
                    standby_announced = True
                time.sleep(0.5)
                continue
            standby_announced = False

            command_id = None
            result = "ok"
            claimed_stop = [None]
            try:
                with open(command_path, "r", encoding="utf-8") as file:
                    command = json.load(file)
                if not isinstance(command, dict):
                    raise ValueError("Command JSON must be an object")
                command_id = str(command["id"])
                command_type = command["type"]

                if command_type == "record":
                    if session is None and not retry_settings.enabled:
                        session = cameraControl.CameraSession(ic)

                    write_status(
                        "recording",
                        True,
                        current_command_id=command_id,
                        last_completed_command_id=last_completed_id,
                    )

                    final_dir, partial_dir = new_recording_paths(command_id)
                    LOGGER.info("Recording command %s started", command_id)

                    next_stop_check = [0.0]

                    def stop_requested():
                        now = time.monotonic()
                        if now < next_stop_check[0]:
                            return False
                        next_stop_check[0] = now + 0.05
                        claimed = claim_command_of_type("stop")
                        if claimed is None:
                            return False
                        claimed_stop[0] = claimed
                        return True

                    retry_result = None
                    if retry_settings.enabled:
                        holder = record_retry.SessionHolder(session)
                        first_paths = [(final_dir, partial_dir)]

                        def primary_paths():
                            # First attempt uses the paths chosen above; retries get fresh names.
                            if first_paths:
                                return first_paths.pop()
                            return new_recording_paths(command_id)

                        try:
                            retry_result = record_retry.record_with_retry(
                                holder,
                                lambda: cameraControl.CameraSession(ic),
                                command_id,
                                primary_paths,
                                stop_requested,
                                retry_settings,
                                LOGGER,
                            )
                        finally:
                            session = holder.session
                        final_dir = retry_result.final_dir
                        partial_dir = retry_result.partial_dir
                        image_count = retry_result.image_count
                    else:
                        image_count = session.record(partial_dir, stop_requested)

                    metadata = {
                        "command": command,
                        "camera": cameraControl.cameraName,
                        "video_format": cameraControl.videoFormat,
                        "fps": cameraControl.fps,
                        "exposure_time_seconds": cameraControl.exposureTime,
                        "gain": cameraControl.gainValue,
                        "image_count": image_count,
                        "completed_at": datetime.now().isoformat(timespec="milliseconds"),
                    }
                    if retry_result is not None:
                        metadata["save"] = retry_result.describe()
                    atomic_write_json(partial_dir / "capture.json", metadata)
                    os.replace(partial_dir, final_dir)

                    last_completed_id = command_id
                    write_status(
                        "idle",
                        last_completed_command_id=command_id,
                        recording_directory=(
                            record_retry.display_path(final_dir, DATA_DIR)
                            if retry_result is not None
                            else str(final_dir.relative_to(DATA_DIR))
                        ),
                        image_count=image_count,
                    )
                    LOGGER.info(
                        "Recording command %s completed: %d images in %s",
                        command_id,
                        image_count,
                        final_dir,
                    )

                elif command_type == "stop":
                    # No live capture runs while idle. This acknowledges stop;
                    # it intentionally does not terminate the queue service.
                    last_completed_id = command_id
                    write_status(
                        "idle", last_completed_command_id=command_id
                    )

                elif command_type == "shutdown":
                    last_completed_id = command_id
                    write_status(
                        "stopped", last_completed_command_id=command_id
                    )
                    result = "shutdown"

                else:
                    raise ValueError(f"Unknown command type: {command_type}")

                archived = archive_command(command_path, DONE)
                if archived is None:
                    print(
                        f"Warning: processed command file disappeared: {command_path}"
                    )
                if command_type == "record" and retry_result is not None:
                    record_retry.write_result(DONE, archived, command_id, retry_result, LOGGER)

            except InterruptedError as exc:
                LOGGER.info("Recording command %s was stopped", command_id)
                archive_command(command_path, ERROR)

                if claimed_stop[0] is not None:
                    stop_path, stop_command = claimed_stop[0]
                    archive_command(stop_path, DONE)
                    stop_id = str(stop_command.get("id", ""))
                    if stop_id:
                        last_completed_id = stop_id
                    write_status("idle", last_completed_command_id=last_completed_id)
                    LOGGER.info("Active recording stopped by command %s", stop_id)
                else:
                    write_status("idle", last_error=str(exc))

            except Exception as exc:
                traceback.print_exc()
                LOGGER.exception("Command %s failed", command_id or command_path.name)
                error_text = f"{type(exc).__name__}: {exc}"
                try:
                    write_status(
                        "error",
                        current_command_id=command_id,
                        last_completed_command_id=last_completed_id,
                        last_error=error_text,
                    )
                except Exception:
                    traceback.print_exc()
                    LOGGER.exception("Could not update error status")

                # Recreate the camera session on the next record after a
                # device/callback failure.
                if session is not None:
                    try:
                        session.close()
                    except Exception:
                        traceback.print_exc()
                        LOGGER.exception("Could not close failed camera session")
                    session = None

                try:
                    archive_command(command_path, ERROR)
                except Exception:
                    # An archive failure is logged but never allowed to stop
                    # the long-running queue loop.
                    traceback.print_exc()
                    LOGGER.exception("Could not archive failed command %s", command_path)

            if result == "shutdown":
                break

    except KeyboardInterrupt:
        print("interrupted by user")
        LOGGER.info("Service interrupted by user")
        try:
            write_status(
                "stopped",
                last_completed_command_id=last_completed_id,
                last_error="Interrupted by user",
            )
        except Exception:
            traceback.print_exc()
            LOGGER.exception("Could not update interrupted status")
    except Exception as exc:
        traceback.print_exc()
        LOGGER.exception("Fatal service error")
        try:
            write_status(
                "error",
                last_completed_command_id=last_completed_id,
                last_error=f"Fatal {type(exc).__name__}: {exc}",
            )
        except Exception:
            traceback.print_exc()
            LOGGER.exception("Could not update fatal-error status")
        raise
    finally:
        if session is not None:
            try:
                session.close()
            except Exception:
                traceback.print_exc()
                LOGGER.exception("Could not close camera session during shutdown")
        if ic is not None:
            try:
                ic.IC_CloseLibrary()
            except Exception:
                traceback.print_exc()
                LOGGER.exception("Could not close the camera library")
        if dll_directory_handle is not None:
            dll_directory_handle.close()
        release_instance_lock(instance_lock)


if __name__ == "__main__":
    main()
