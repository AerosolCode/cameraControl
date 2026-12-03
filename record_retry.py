"""Optional retry / reopen / local-fallback for one record command.

既定では何もしない（設定ファイル camera-retry.json がなければ、今と同じく 1 回だけ撮って、
失敗したらその命令をエラーにする）。

設定ファイル（main.py / CameraControlService.exe と同じフォルダーの camera-retry.json）:

    {
      "retryCount": 2,          # 失敗したとき、カメラを開き直して撮り直す回数（既定 0）
      "retryDelaySec": 2.0,     # 撮り直す前に待つ時間 [s]（既定 2）
      "fallbackDir": "D:/CameraBackup"   # それでも駄目なら、ここに 1 回撮る（既定 なし）
    }

撮り直しの対象は、保存先に書けない・カメラが使用中・応答しないなど、record が例外を出した場合。
stop 命令による中断（InterruptedError）は撮り直さない。
すべて失敗したときだけ例外を出す（main.py が今と同じくその命令を error/ に移す）。
"""

import json
import re
import time
from datetime import datetime
from pathlib import Path

SETTINGS_FILE = "camera-retry.json"


class RetrySettings:
    def __init__(self, retry_count=0, retry_delay_sec=2.0, fallback_dir=None):
        self.retry_count = retry_count
        self.retry_delay_sec = retry_delay_sec
        self.fallback_dir = Path(fallback_dir) if fallback_dir else None

    @property
    def enabled(self):
        return self.retry_count > 0 or self.fallback_dir is not None

    def __repr__(self):
        return (
            f"RetrySettings(retryCount={self.retry_count}, "
            f"retryDelaySec={self.retry_delay_sec}, fallbackDir={self.fallback_dir})"
        )


def load_settings(path, log=None):
    """Read camera-retry.json. Missing file or invalid values -> defaults (disabled)."""
    path = Path(path)
    if not path.exists():
        return RetrySettings()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError("settings must be a JSON object")
        count = int(data.get("retryCount", 0))
        delay = float(data.get("retryDelaySec", 2.0))
        fallback = data.get("fallbackDir") or None
        if count < 0 or count > 20:
            raise ValueError("retryCount must be 0-20")
        if delay < 0 or delay > 600:
            raise ValueError("retryDelaySec must be 0-600")
        if fallback is not None and not isinstance(fallback, str):
            raise ValueError("fallbackDir must be a string")
        return RetrySettings(count, delay, fallback)
    except Exception as exc:  # noqa: BLE001 - settings errors must not stop the service
        if log is not None:
            log.warning("Ignoring %s (%s); retry/fallback disabled", path, exc)
        return RetrySettings()


class SessionHolder:
    """Keeps the current camera session so main.py sees reopen/close done here."""

    def __init__(self, session):
        self.session = session


class RecordResult:
    def __init__(self, final_dir, partial_dir, image_count, attempts, fallback):
        self.final_dir = final_dir
        self.partial_dir = partial_dir
        self.image_count = image_count
        self.attempts = attempts
        self.fallback = fallback

    def describe(self):
        return {
            "saved_to": str(self.final_dir),
            "fallback": self.fallback,
            "attempt_count": len(self.attempts),
            "attempts": self.attempts,
        }


def _safe_name(command_id):
    safe = re.sub(r"[^A-Za-z0-9_.-]+", "_", str(command_id)).strip("._")
    return safe or datetime.now().strftime("record_%Y%m%d_%H%M%S_%f")


def fallback_paths(fallback_dir, command_id):
    """Unused final / partial directories under the fallback root."""
    base = _safe_name(command_id)
    final_path = Path(fallback_dir) / base
    partial_path = Path(fallback_dir) / f"{base}.partial"
    if final_path.exists() or partial_path.exists():
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")[:-3]
        final_path = Path(fallback_dir) / f"{base}_{stamp}"
        partial_path = Path(fallback_dir) / f"{base}_{stamp}.partial"
    return final_path, partial_path


def record_with_retry(
    holder,
    open_session,
    command_id,
    primary_paths,
    stop_requested,
    settings,
    log,
    sleep=time.sleep,
):
    """Record once, then retry with a reopened camera, then try the fallback directory.

    holder        : SessionHolder (its .session may be None; it is reopened when needed)
    open_session  : () -> new camera session
    primary_paths : () -> (final_dir, partial_dir) in the normal recordings folder
    Returns RecordResult. Raises RuntimeError only when every attempt failed.
    """
    plan = [("primary", primary_paths)] * (1 + settings.retry_count)
    if settings.fallback_dir is not None:
        plan.append(("fallback", lambda: fallback_paths(settings.fallback_dir, command_id)))

    attempts = []
    last_exc = None
    for index, (kind, make_paths) in enumerate(plan):
        partial_dir = None
        try:
            if holder.session is None:
                holder.session = open_session()
            final_dir, partial_dir = make_paths()
            Path(partial_dir).parent.mkdir(parents=True, exist_ok=True)
            image_count = holder.session.record(partial_dir, stop_requested)
            attempts.append({"attempt": index + 1, "target": kind, "directory": str(final_dir), "result": "ok"})
            if index > 0:
                log.warning(
                    "Recording command %s succeeded on attempt %d (%s): %s",
                    command_id, index + 1, kind, final_dir,
                )
            return RecordResult(final_dir, partial_dir, image_count, attempts, kind == "fallback")
        except InterruptedError:
            raise  # stop command: never retried
        except Exception as exc:  # noqa: BLE001
            last_exc = exc
            attempts.append({
                "attempt": index + 1,
                "target": kind,
                "directory": str(partial_dir) if partial_dir is not None else None,
                "result": f"{type(exc).__name__}: {exc}",
            })
            log.warning(
                "Recording command %s attempt %d/%d (%s) failed: %s",
                command_id, index + 1, len(plan), kind, exc,
            )
            # Reopen the camera before the next attempt.
            if holder.session is not None:
                try:
                    holder.session.close()
                except Exception:  # noqa: BLE001
                    log.exception("Could not close camera session before retry")
                holder.session = None
            if index + 1 < len(plan) and settings.retry_delay_sec > 0:
                sleep(settings.retry_delay_sec)

    summary = "; ".join(f"#{a['attempt']} {a['target']}: {a['result']}" for a in attempts)
    raise RuntimeError(f"All {len(attempts)} recording attempts failed ({summary})") from last_exc


def display_path(final_dir, data_dir):
    """Relative to Camera/ when possible (as today), otherwise absolute (fallback)."""
    try:
        return str(Path(final_dir).relative_to(data_dir))
    except ValueError:
        return str(final_dir)


def write_result(done_dir, archived_command, command_id, result, log):
    """Write done/<command>.result.json with where the images were saved."""
    try:
        if archived_command is not None:
            path = Path(archived_command).with_name(Path(archived_command).stem + ".result.json")
        else:
            path = Path(done_dir) / f"{_safe_name(command_id)}.result.json"
        data = {"id": command_id, "image_count": result.image_count}
        data.update(result.describe())
        tmp = path.with_name(f".{path.name}.tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(path)
        return path
    except Exception:  # noqa: BLE001 - the recording itself succeeded
        log.exception("Could not write the command result for %s", command_id)
        return None
