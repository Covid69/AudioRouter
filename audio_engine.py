"""
Audio routing engine — captures system audio and routes it to multiple
output devices simultaneously.

Platform strategies:
  Windows : WASAPI loopback — passively captures the default output device
  Linux   : Creates a virtual PulseAudio/PipeWire sink called "Audio Router"
"""

import platform
import shutil
import subprocess
import threading

import numpy as np
import sounddevice as sd

SYSTEM = platform.system()


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _get_wasapi_hostapi_index():
    """Return the index of the WASAPI host API, or None."""
    for i, api in enumerate(sd.query_hostapis()):
        if "wasapi" in api["name"].lower():
            return i
    return None


def get_output_devices(exclude_indices=None):
    """Return (index, name, max_channels) for available output devices.

    On Windows only WASAPI devices are listed (to match the loopback
    capture device indices and prevent feedback).
    """
    if exclude_indices is None:
        exclude_indices = set()
    devices = sd.query_devices()
    result = []

    if SYSTEM == "Windows":
        wasapi_idx = _get_wasapi_hostapi_index()
        if wasapi_idx is not None:
            for i, d in enumerate(devices):
                if (d["max_output_channels"] > 0
                        and i not in exclude_indices
                        and d["hostapi"] == wasapi_idx):
                    result.append((i, d["name"], d["max_output_channels"]))
        # Fallback to all output devices if WASAPI list empty
        if not result:
            for i, d in enumerate(devices):
                if d["max_output_channels"] > 0 and i not in exclude_indices:
                    result.append((i, d["name"], d["max_output_channels"]))
    else:
        for i, d in enumerate(devices):
            if d["max_output_channels"] > 0 and i not in exclude_indices:
                result.append((i, d["name"], d["max_output_channels"]))

    return result


# ---------------------------------------------------------------------------
# Linux virtual sink (PulseAudio / PipeWire)
# ---------------------------------------------------------------------------

class _LinuxVirtualSink:
    """Creates and manages a PulseAudio/PipeWire null sink named
    "Audio Router" so it appears as a real output device in the OS."""

    SINK_NAME = "AudioRouter"

    def __init__(self):
        self.module_id = None
        self.monitor_device_index = None
        self._original_default = None

    @property
    def available(self):
        return shutil.which("pactl") is not None

    def create(self):
        if not self.available:
            raise RuntimeError("pactl not found — install PulseAudio or PipeWire")

        self._cleanup_stale()

        # Remember current default sink so we can restore on exit
        res = subprocess.run(
            ["pactl", "get-default-sink"],
            capture_output=True, text=True,
        )
        if res.returncode == 0:
            self._original_default = res.stdout.strip()

        # Create the null sink
        res = subprocess.run(
            [
                "pactl", "load-module", "module-null-sink",
                f"sink_name={self.SINK_NAME}",
                'sink_properties=device.description="Audio Router"',
                "rate=48000", "channels=2",
            ],
            capture_output=True, text=True,
        )
        if res.returncode != 0:
            raise RuntimeError(
                f"Failed to create virtual sink: {res.stderr.strip()}"
            )
        self.module_id = res.stdout.strip()

        # Set as default so all apps automatically send audio here
        subprocess.run(
            ["pactl", "set-default-sink", self.SINK_NAME],
            capture_output=True,
        )

        # Move currently-playing streams to our sink
        self._move_streams(self.SINK_NAME)

        # Refresh sounddevice so the new device appears
        sd._terminate()
        sd._initialize()

        self.monitor_device_index = self._find_monitor()

    def _find_monitor(self):
        for i, d in enumerate(sd.query_devices()):
            if d["max_input_channels"] > 0:
                name_l = d["name"].lower()
                if "audio router" in name_l or "audiorouter" in name_l:
                    return i
        return None

    def _cleanup_stale(self):
        """Remove any leftover AudioRouter module from a previous run."""
        res = subprocess.run(
            ["pactl", "list", "short", "modules"],
            capture_output=True, text=True,
        )
        for line in res.stdout.splitlines():
            if self.SINK_NAME in line and "module-null-sink" in line:
                mid = line.split()[0]
                subprocess.run(
                    ["pactl", "unload-module", mid],
                    capture_output=True,
                )

    def _move_streams(self, target):
        """Move all active sink-inputs to *target*."""
        res = subprocess.run(
            ["pactl", "list", "short", "sink-inputs"],
            capture_output=True, text=True,
        )
        for line in res.stdout.splitlines():
            parts = line.split()
            if parts:
                subprocess.run(
                    ["pactl", "move-sink-input", parts[0], target],
                    capture_output=True,
                )

    def destroy(self):
        """Restore the original default sink and unload our module."""
        if self._original_default:
            subprocess.run(
                ["pactl", "set-default-sink", self._original_default],
                capture_output=True,
            )
            self._move_streams(self._original_default)
        if self.module_id:
            subprocess.run(
                ["pactl", "unload-module", self.module_id],
                capture_output=True,
            )
            self.module_id = None
        self.monitor_device_index = None


# ---------------------------------------------------------------------------
# Output stream wrapper
# ---------------------------------------------------------------------------

class OutputStream:
    """Wraps a single output stream with its own volume and mute state."""

    def __init__(self, device_index, device_name, channels, samplerate):
        self.device_index = device_index
        self.device_name = device_name
        self.channels = channels
        self.samplerate = samplerate
        self.volume = 1.0
        self.muted = False
        self._stream = None
        self._lock = threading.Lock()
        self._buffer = np.zeros((0, channels), dtype="float32")

    def open(self):
        self._stream = sd.OutputStream(
            device=self.device_index,
            samplerate=self.samplerate,
            channels=self.channels,
            dtype="float32",
            blocksize=1024,
            callback=self._callback,
        )
        self._stream.start()

    def _callback(self, outdata, frames, time_info, status):
        with self._lock:
            n = min(self._buffer.shape[0], frames)
            if n > 0:
                data = self._buffer[:n]
                if data.shape[1] < self.channels:
                    data = np.pad(
                        data,
                        ((0, 0), (0, self.channels - data.shape[1])),
                        mode="edge",
                    )
                elif data.shape[1] > self.channels:
                    data = data[:, : self.channels]
                gain = 0.0 if self.muted else self.volume
                outdata[:n] = data * gain
                self._buffer = self._buffer[n:]
            else:
                n = 0
            if n < frames:
                outdata[n:] = 0.0

    def push_audio(self, data: np.ndarray):
        with self._lock:
            self._buffer = np.concatenate([self._buffer, data], axis=0)
            max_samples = int(self.samplerate * 0.5)
            if self._buffer.shape[0] > max_samples:
                self._buffer = self._buffer[-max_samples:]

    def close(self):
        if self._stream is not None:
            self._stream.stop()
            self._stream.close()
            self._stream = None


# ---------------------------------------------------------------------------
# Router
# ---------------------------------------------------------------------------

class AudioRouter:
    """Captures system audio and fans it out to multiple output devices."""

    def __init__(self):
        self._input_stream = None
        self._output_streams: dict[int, OutputStream] = {}
        self._capture_device_index = None
        self._capture_device_name = ""
        self._capture_use_output_channels = False  # True for WASAPI loopback
        self._samplerate = 48000
        self._channels = 2
        self._running = False
        self._peak_level = 0.0
        self._linux_sink: _LinuxVirtualSink | None = None
        self._exclude_indices: set[int] = set()

    # -- properties --------------------------------------------------------

    @property
    def is_running(self):
        return self._running

    @property
    def peak_level(self):
        return self._peak_level

    @property
    def capture_device_name(self):
        return self._capture_device_name

    @property
    def exclude_indices(self):
        return self._exclude_indices

    @property
    def is_setup(self):
        return self._capture_device_index is not None

    # -- setup -------------------------------------------------------------

    def setup(self):
        """Auto-detect and configure system audio capture.

        Windows — WASAPI loopback on the default output device.
        Linux   — creates an "Audio Router" virtual PulseAudio sink.
        """
        if SYSTEM == "Linux":
            self._setup_linux()
        elif SYSTEM == "Windows":
            self._setup_windows()
        else:
            raise RuntimeError(f"Unsupported platform: {SYSTEM}")

    def _setup_linux(self):
        sink = _LinuxVirtualSink()
        sink.create()
        self._linux_sink = sink
        if sink.monitor_device_index is None:
            raise RuntimeError(
                "Virtual sink created but its monitor source was not found.\n"
                "Try restarting PulseAudio / PipeWire."
            )
        self._capture_device_index = sink.monitor_device_index
        self._capture_device_name = "Audio Router (virtual sink)"
        self._capture_use_output_channels = False
        self._exclude_indices = set()

    def _setup_windows(self):
        wasapi_idx = _get_wasapi_hostapi_index()
        if wasapi_idx is None:
            raise RuntimeError("WASAPI audio API not available on this system")

        hostapi = sd.query_hostapis(wasapi_idx)
        dev_idx = hostapi["default_output_device"]
        if dev_idx < 0:
            raise RuntimeError("No default WASAPI output device found")

        dev_info = sd.query_devices(dev_idx)
        self._capture_device_index = dev_idx
        self._capture_device_name = dev_info["name"]
        self._capture_use_output_channels = True
        # Exclude this device from the output list to prevent feedback
        self._exclude_indices = {dev_idx}

    # -- refresh ------------------------------------------------------------

    def refresh_source(self):
        """Re-detect the system audio capture source.

        Useful on Windows when the user switches default output device.
        If routing is active it will be stopped, source re-detected, and
        routing restarted.
        """
        was_running = self._running
        if was_running:
            self.stop()

        if SYSTEM == "Linux":
            # On Linux the virtual sink we created is still valid,
            # just refresh sounddevice in case devices changed.
            sd._terminate()
            sd._initialize()
            if self._linux_sink:
                idx = self._linux_sink._find_monitor()
                if idx is not None:
                    self._capture_device_index = idx
        elif SYSTEM == "Windows":
            self._setup_windows()

        if was_running:
            self.start()

    # -- output management -------------------------------------------------

    def add_output(self, device_index, device_name, channels=2):
        if device_index in self._output_streams:
            return
        out = OutputStream(device_index, device_name, channels, self._samplerate)
        self._output_streams[device_index] = out
        if self._running:
            out.open()

    def remove_output(self, device_index):
        out = self._output_streams.pop(device_index, None)
        if out:
            out.close()

    def set_output_volume(self, device_index, volume):
        out = self._output_streams.get(device_index)
        if out:
            out.volume = max(0.0, min(1.0, volume))

    def set_output_mute(self, device_index, muted):
        out = self._output_streams.get(device_index)
        if out:
            out.muted = muted

    # -- transport ---------------------------------------------------------

    def _input_callback(self, indata, frames, time_info, status):
        data = indata.copy()
        self._peak_level = float(np.max(np.abs(data)))
        for out in list(self._output_streams.values()):
            out.push_audio(data)

    def start(self):
        if self._running:
            return
        if self._capture_device_index is None:
            raise ValueError("setup() has not been called")

        dev_info = sd.query_devices(self._capture_device_index)

        # WASAPI loopback: the device is an output device, so read
        # channel count from max_output_channels instead of max_input.
        if self._capture_use_output_channels:
            max_ch = dev_info["max_output_channels"]
        else:
            max_ch = dev_info["max_input_channels"]

        self._samplerate = int(dev_info["default_samplerate"])
        self._channels = min(2, max_ch)

        # Open all output streams first
        for out in self._output_streams.values():
            out.samplerate = self._samplerate
            out.open()

        # Open the capture stream
        self._input_stream = sd.InputStream(
            device=self._capture_device_index,
            samplerate=self._samplerate,
            channels=self._channels,
            dtype="float32",
            blocksize=1024,
            callback=self._input_callback,
        )
        self._input_stream.start()
        self._running = True

    def stop(self):
        if not self._running:
            return
        self._running = False

        if self._input_stream:
            self._input_stream.stop()
            self._input_stream.close()
            self._input_stream = None

        for out in self._output_streams.values():
            out.close()

        self._peak_level = 0.0

    def stop_and_clear(self):
        self.stop()
        self._output_streams.clear()

    def cleanup(self):
        """Remove virtual devices. Call on app exit."""
        self.stop_and_clear()
        if self._linux_sink:
            self._linux_sink.destroy()
            self._linux_sink = None
