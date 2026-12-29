"""On-device microphone capture and Whisper speech-to-text for Ember Glass.

Audio never leaves this computer. Qt captures 16 kHz mono PCM; faster-whisper
runs the locally cached base.en model on CPU. No cloud speech provider is used.
"""

from __future__ import annotations

import logging
import threading
import time

import numpy as np
from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtMultimedia import QAudioFormat, QAudioSource, QMediaDevices

log = logging.getLogger("ember_glass.voice")
SAMPLE_RATE = 16000


class VoiceController(QObject):
    changed = Signal()
    # text, should_auto_submit
    transcript = Signal(str, bool)

    def __init__(self, model_name: str = "base.en", parent: QObject | None = None):
        super().__init__(parent)
        self.model_name = model_name
        self._status = "idle"  # idle | listening | transcribing | error
        self._mode = "click"  # click toggle or hold-to-talk
        self._source: QAudioSource | None = None
        self._device = None
        self._pcm = bytearray()
        self._level = 0.0
        self._began = 0.0
        self._auto_submit = True
        self._message = ""
        self._model = None
        self._last_text = ""
        self._seq = 0
        self._last_submitted = False
        self._device_info = QMediaDevices.defaultAudioInput()
        self._available = not self._device_info.isNull()
        self._drain_timer = QTimer(self)
        self._drain_timer.setInterval(70)
        self._drain_timer.timeout.connect(self._drain)
        if not self._available:
            self._message = "No microphone was found. Connect one and reopen Ember Glass."

    # ------------------------------------------------------------------ state
    def state(self) -> dict:
        return {
            "status": self._status, "available": self._available,
            "device": self._device_info.description() if self._available else "",
            "model": "Local Whisper base.en · English · on this PC",
            "level": round(float(self._level), 3), "message": self._message,
            "last_text": self._last_text, "seq": self._seq, "submitted": self._last_submitted,
            "recording_ms": int((time.monotonic() - self._began) * 1000) if self._status == "listening" else 0,
        }

    def _set(self, status: str, message: str = "") -> None:
        self._status = status
        self._message = message
        self.changed.emit()

    # --------------------------------------------------------------- recording
    def start_recording(self, mode: str = "click") -> bool:
        if self._status != "idle":
            return False
        if not self._available:
            self._set("error", "No microphone was found. Connect one and reopen Ember Glass.")
            return False
        fmt = QAudioFormat()
        fmt.setSampleRate(SAMPLE_RATE)
        fmt.setChannelCount(1)
        fmt.setSampleFormat(QAudioFormat.SampleFormat.Int16)
        # Use the current default every time, not a stale startup device.
        self._device_info = QMediaDevices.defaultAudioInput()
        if not fmt.isValid() or not self._device_info.isFormatSupported(fmt):
            self._set("error", "Your microphone does not offer 16 kHz mono input. Choose another input device in Windows settings.")
            return False
        try:
            self._pcm = bytearray()
            self._level = 0.0
            self._mode = mode
            self._auto_submit = True
            self._began = time.monotonic()
            self._source = QAudioSource(self._device_info, fmt, self)
            self._source.setBufferSize(SAMPLE_RATE * 2 * 2)
            self._device = self._source.start()
            if self._device is None:
                raise RuntimeError("the microphone did not start")
            self._device.readyRead.connect(self._drain)
            self._drain_timer.start()
            log.info("recording started mode=%s device=%s", mode, self._device_info.description())
            self._set("listening")
            return True
        except Exception as exc:
            log.exception("could not start microphone")
            self._cleanup_audio()
            self._set("error", "Could not start the microphone: " + str(exc))
            return False

    def _drain(self) -> None:
        if self._source is None or self._device is None:
            return
        try:
            data = self._device.readAll()
            raw = bytes(data.data()) if hasattr(data, "data") else bytes(data)
            if raw:
                self._pcm.extend(raw)
                # RMS over complete int16 samples gives a gentle bars animation.
                usable = len(raw) - len(raw) % 2
                if usable:
                    arr = np.frombuffer(raw[:usable], dtype=np.int16).astype(np.float32) / 32768.0
                    rms = float(np.sqrt(np.mean(arr * arr)))
                    level = min(1.0, rms * 12.0)
                    # Fast attack, slow decay. Avoid flooding WebChannel at 60fps.
                    self._level = max(level, self._level * 0.82)
                    if self._status == "listening":
                        self.changed.emit()
            # Safety rail: do not record forever if the key gets stuck.
            if self._status == "listening" and time.monotonic() - self._began > 95:
                log.info("recording hit 95 second cap; transcribing")
                self.stop_recording()
        except Exception:
            log.exception("microphone read failed")
            self._cleanup_audio()
            self._set("error", "The microphone stopped unexpectedly. Try again.")

    def stop_recording(self, submit: bool = True) -> bool:
        if self._status != "listening":
            return False
        self._drain()
        self._cleanup_audio()
        pcm = bytes(self._pcm)
        seconds = len(pcm) / (SAMPLE_RATE * 2)
        log.info("recording stopped seconds=%.2f bytes=%s", seconds, len(pcm))
        if not submit:
            self._level = 0.0
            self._set("idle", "")
            return True
        if seconds < 0.18:
            self._level = 0.0
            self._set("idle", "That was too quick. Hold Ctrl + Space while you speak.")
            return False
        self._level = 0.0
        self._set("transcribing", "Turning your voice into text on this PC…")
        threading.Thread(target=self._transcribe_worker, args=(pcm, self._auto_submit), name="EmberGlassWhisper", daemon=True).start()
        return True

    def cancel_recording(self) -> bool:
        return self.stop_recording(submit=False)

    def toggle(self) -> bool:
        if self._status == "idle":
            self._message = ""
            return self.start_recording("click")
        if self._status == "listening" and self._mode == "click":
            return self.stop_recording()
        if self._status == "error":
            self._message = ""
            self._status = "idle"
            return self.start_recording("click")
        return False

    def _cleanup_audio(self) -> None:
        self._drain_timer.stop()
        src, dev = self._source, self._device
        self._source = None
        self._device = None
        if dev is not None:
            try:
                dev.readyRead.disconnect(self._drain)
            except Exception:
                pass
        if src is not None:
            try:
                src.stop()
            except Exception:
                pass
            src.deleteLater()

    # ------------------------------------------------------------ transcription
    def _transcribe_worker(self, pcm: bytes, auto_submit: bool) -> None:
        try:
            if self._model is None:
                from faster_whisper import WhisperModel
                log.info("loading local whisper model=%s", self.model_name)
                self._model = WhisperModel(self.model_name, device="cpu", compute_type="int8", cpu_threads=6)
                log.info("local whisper model loaded")
            audio = np.frombuffer(pcm, dtype=np.int16).astype(np.float32) / 32768.0
            segments, info = self._model.transcribe(
                audio, language="en", beam_size=3, vad_filter=True,
                vad_parameters={"min_silence_duration_ms": 250},
                condition_on_previous_text=False, without_timestamps=True,
            )
            text = " ".join(seg.text.strip() for seg in segments if seg.text.strip()).strip()
            log.info("transcription complete chars=%s language=%s duration=%.2f", len(text), getattr(info, "language", ""), getattr(info, "duration", 0.0))
            self._last_text = text
            self._seq += 1
            # Main-thread controller confirms acceptance before auto-submit.
            self._last_submitted = False
            if text:
                self._status = "idle"
                self._message = ""
            else:
                self._status = "idle"
                self._message = "I didn’t catch any words. Hold Ctrl + Space and speak again."
            self.transcript.emit(text, bool(text) and auto_submit)
        except Exception as exc:
            log.exception("local transcription failed")
            self._status = "error"
            self._message = "Voice ran into a problem: " + str(exc)
        self.changed.emit()

    def shutdown(self) -> None:
        if self._status == "listening":
            self._cleanup_audio()
            self._status = "idle"
