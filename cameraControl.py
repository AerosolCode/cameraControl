"""Camera acquisition for the electrospray logger.

The camera is opened once and the grabber/callback are reused for all record
commands.  This module deliberately puts a time limit on acquisition: a
camera or callback failure must become a command error, not hang the service.
"""

import ctypes
import time
from pathlib import Path

import cv2
import numpy as np

import tisgrabber as tis


cameraName = "DMK 37BUX287"
videoFormat = "Y800 (640x480)"
fps = 100.0
exposureTime = 1e-5
gainValue = 15.0
bufferSize = 200
captureTimeout = max(10.0, bufferSize / fps * 5.0)


class CameraSession:
    """Reuse one grabber and capture a fixed-size burst on each command."""

    class _Userdata(ctypes.Structure):
        def __init__(self):
            super().__init__()
            self.Value1 = 0
            self.firstindex = -1

    def __init__(self, ic):
        self.ic = ic
        self._capturing = False
        self._closed = False
        self._callback_error = None
        self.hGrabber = ic.IC_CreateGrabber()

        if not self.hGrabber:
            raise RuntimeError("Could not create a camera grabber")

        try:
            ic.IC_OpenVideoCaptureDevice(self.hGrabber, tis.T(cameraName))
            if not ic.IC_IsDevValid(self.hGrabber):
                raise RuntimeError(f"Could not open camera: {cameraName}")

            self._configure()

            # Keep both objects alive for the full session. ctypes callbacks
            # can crash after their Python objects have been garbage-collected.
            self._ud = self._Userdata()
            self._cbptr = ic.FRAMEREADYCALLBACKEX(self._frame_cb)

            if ic.IC_SetFrameReadyCallbackEx(
                self.hGrabber, self._cbptr, self._ud
            ) != tis.IC_SUCCESS:
                raise RuntimeError("Could not set the frame callback")
            if ic.IC_SetRingBufferSize(
                self.hGrabber, bufferSize
            ) != tis.IC_SUCCESS:
                raise RuntimeError(
                    f"Could not allocate a {bufferSize}-frame ring buffer"
                )
            # The SDK uses 0 for continuous mode and 1 for snap mode.
            if ic.IC_SetContinuousMode(self.hGrabber, 0) != tis.IC_SUCCESS:
                raise RuntimeError("Could not enable continuous capture mode")
        except Exception:
            self.close()
            raise

    def _configure(self):
        ic, h = self.ic, self.hGrabber

        if ic.IC_SetVideoFormat(h, tis.T(videoFormat)) != tis.IC_SUCCESS:
            raise RuntimeError(f"Unsupported video format: {videoFormat}")
        if ic.IC_SetFrameRate(h, ctypes.c_float(fps)) != tis.IC_SUCCESS:
            raise RuntimeError(f"Unsupported frame rate: {fps}")

        ic.IC_SetPropertySwitch(h, tis.T("Exposure"), tis.T("Auto"), 0)
        ic.IC_SetPropertyAbsoluteValue(
            h,
            tis.T("Exposure"),
            tis.T("Value"),
            ctypes.c_float(exposureTime),
        )
        exposure = ctypes.c_float()
        expmin = ctypes.c_float()
        expmax = ctypes.c_float()
        ic.IC_GetPropertyAbsoluteValue(
            h, tis.T("Exposure"), tis.T("Value"), exposure
        )
        ic.IC_GetPropertyAbsoluteValueRange(
            h, tis.T("Exposure"), tis.T("Value"), expmin, expmax
        )
        print(
            "Exposure Time: {0}, range: {1} - {2}".format(
                exposure.value, expmin.value, expmax.value
            )
        )

        ic.IC_SetPropertySwitch(h, tis.T("Gain"), tis.T("Auto"), 0)
        ic.IC_SetPropertyAbsoluteValue(
            h, tis.T("Gain"), tis.T("Value"), ctypes.c_float(gainValue)
        )
        gain = ctypes.c_float()
        gainmin = ctypes.c_long()
        gainmax = ctypes.c_long()
        ic.IC_GetPropertyAbsoluteValue(h, tis.T("Gain"), tis.T("Value"), gain)
        ic.IC_GetPropertyValueRange(
            h, tis.T("Gain"), tis.T("Value"), gainmin, gainmax
        )
        print(
            "Gain: {0}, range: {1} - {2}".format(
                gain.value, gainmin.value, gainmax.value
            )
        )

    def _frame_cb(self, hGrabber, hMemBuffer, framenumber, pData):
        if not self._capturing:
            return
        try:
            pData.Value1 += 1
            if pData.firstindex == -1:
                # The SDK declaration is int*, not long*.
                index = ctypes.c_int()
                if (
                    self.ic.IC_MemBufferGetIndex(hMemBuffer, index)
                    != tis.IC_SUCCESS
                ):
                    raise RuntimeError("Could not get the ring-buffer index")
                pData.firstindex = index.value
        except Exception as exc:
            # ctypes cannot propagate callback exceptions to record().
            self._callback_error = exc

    def _save_one(self, buffer_index, sequence, output_dir):
        mem_buffer = ctypes.c_void_p()
        if (
            self.ic.IC_GetMemBuffer(
                self.hGrabber, buffer_index, mem_buffer
            )
            != tis.IC_SUCCESS
        ):
            raise RuntimeError(f"Could not get ring buffer {buffer_index}")

        try:
            width = ctypes.c_int()
            height = ctypes.c_int()
            bits_per_pixel = ctypes.c_int()
            if (
                self.ic.IC_GetMemBufferDescription(
                    mem_buffer, width, height, bits_per_pixel
                )
                != tis.IC_SUCCESS
            ):
                raise RuntimeError(
                    f"Could not describe ring buffer {buffer_index}"
                )

            if width.value <= 0 or height.value <= 0 or bits_per_pixel.value <= 0:
                raise RuntimeError("Camera returned an invalid image size")

            bytes_per_pixel = (bits_per_pixel.value + 7) // 8
            data_size = width.value * height.value * bytes_per_pixel
            image_ptr = ctypes.c_void_p()
            if (
                self.ic.IC_MemBufferGetDataPtr(mem_buffer, image_ptr)
                != tis.IC_SUCCESS
            ):
                raise RuntimeError(f"Could not read ring buffer {buffer_index}")
            if not image_ptr.value:
                raise RuntimeError(f"Ring buffer {buffer_index} has no data")

            image_data = ctypes.cast(
                image_ptr, ctypes.POINTER(ctypes.c_ubyte * data_size)
            )
            if bytes_per_pixel == 1:
                shape = (height.value, width.value)
            else:
                shape = (height.value, width.value, bytes_per_pixel)
            image = np.ndarray(
                buffer=image_data.contents, dtype=np.uint8, shape=shape
            )
            image = cv2.flip(image, 0)

            output_path = output_dir / f"{sequence:04d}.png"
            if not cv2.imwrite(str(output_path), image):
                raise RuntimeError(f"Could not save image: {output_path}")
        finally:
            self.ic.IC_ReleaseMemBuffer(ctypes.byref(mem_buffer))

    def record(self, output_dir, stop_requested=None):
        """Capture one burst and return the number of saved PNG files."""
        if self._closed or not self.ic.IC_IsDevValid(self.hGrabber):
            raise RuntimeError("Camera is not valid during record")

        output_dir = Path(output_dir)
        output_dir.mkdir(parents=True, exist_ok=False)

        self._ud.Value1 = 0
        self._ud.firstindex = -1
        self._callback_error = None
        self._capturing = True
        started = False

        try:
            if self.ic.IC_StartLive(self.hGrabber, 0) != tis.IC_SUCCESS:
                raise RuntimeError("Could not start camera capture")
            started = True
            deadline = time.monotonic() + captureTimeout

            while self._ud.Value1 < bufferSize:
                if stop_requested is not None and stop_requested():
                    raise InterruptedError("Camera recording stopped by command")
                if self._callback_error is not None:
                    raise RuntimeError(
                        f"Camera callback failed: {self._callback_error}"
                    )
                if not self.ic.IC_IsDevValid(self.hGrabber):
                    raise RuntimeError("Camera disconnected during capture")
                if time.monotonic() >= deadline:
                    raise TimeoutError(
                        f"Timed out after {captureTimeout:.1f}s waiting for "
                        f"camera frames ({self._ud.Value1}/{bufferSize})"
                    )
                time.sleep(0.002)
        finally:
            self._capturing = False
            if started and self.ic.IC_IsDevValid(self.hGrabber):
                self.ic.IC_StopLive(self.hGrabber)

        first_index = self._ud.firstindex
        if first_index < 0:
            raise RuntimeError("No camera frames were received")

        # Keep one slot unused because the SDK may already be starting to
        # overwrite the final slot by the time live capture stops.
        image_count = bufferSize - 1
        for sequence in range(image_count):
            if stop_requested is not None and stop_requested():
                raise InterruptedError("Camera recording stopped while saving images")
            buffer_index = (first_index + sequence) % bufferSize
            self._save_one(buffer_index, sequence, output_dir)

        return image_count

    def close(self):
        if self._closed:
            return
        self._closed = True
        self._capturing = False
        if self.hGrabber and self.ic.IC_IsDevValid(self.hGrabber):
            self.ic.IC_StopLive(self.hGrabber)
        if self.hGrabber:
            # tisgrabber.py declares HGRABBER**, hence byref here.
            self.ic.IC_ReleaseGrabber(ctypes.byref(self.hGrabber))
