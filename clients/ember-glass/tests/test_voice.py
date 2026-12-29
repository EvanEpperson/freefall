"""Voice worker tests with a synthetic ASR; no microphone or model download needed."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

pytest.importorskip("PySide6")
from PySide6.QtCore import QCoreApplication

from ember_glass.voice import VoiceController


class FakeModel:
    def __init__(self):
        self.calls = []

    def transcribe(self, audio, **options):
        self.calls.append((len(audio), options))
        return iter([SimpleNamespace(text="  Open Notepad "), SimpleNamespace(text="and type hello.\n"), SimpleNamespace(text="   ")]), SimpleNamespace(language="en", duration=1.0)


@pytest.fixture(scope="module")
def qt_app():
    app = QCoreApplication.instance() or QCoreApplication([])
    return app


def test_worker_uses_segment_text_and_publishes_one_automatic_transcript(qt_app):
    voice = VoiceController("base.en")
    voice._model = FakeModel()
    heard = []
    voice.transcript.connect(lambda text, auto: heard.append((text, auto)))
    voice._transcribe_worker(b"\x00\x00" * 8000, True)
    assert voice.state()["status"] == "idle"
    assert voice.state()["last_text"] == "Open Notepad and type hello."
    assert voice.state()["message"] == ""
    assert heard == [("Open Notepad and type hello.", True)]
    samples, options = voice._model.calls[0]
    assert samples == 8000
    assert options["language"] == "en" and options["beam_size"] == 3
    assert options["without_timestamps"] is True and options["condition_on_previous_text"] is False
    assert options["vad_filter"] is True


def test_worker_turns_silence_into_a_helpful_empty_result(qt_app):
    voice = VoiceController("base.en")
    empty = SimpleNamespace(transcribe=lambda audio, **options: (iter([]), SimpleNamespace(language="en", duration=0.0)))
    voice._model = empty
    heard = []
    voice.transcript.connect(lambda text, auto: heard.append((text, auto)))
    voice._transcribe_worker(b"\x00\x00" * 8000, True)
    assert voice.state()["status"] == "idle" and voice.state()["last_text"] == ""
    assert "didn’t catch any words" in voice.state()["message"]
    assert heard == [("", False)]


def test_worker_surfaces_failure_and_never_auto_submits(qt_app):
    voice = VoiceController("base.en")
    def broken(audio, **options):
        raise RuntimeError("model unavailable")
    voice._model = SimpleNamespace(transcribe=broken)
    heard = []
    voice.transcript.connect(lambda text, auto: heard.append((text, auto)))
    voice._transcribe_worker(b"\x00\x00" * 8000, True)
    assert voice.state()["status"] == "error"
    assert "Voice ran into a problem" in voice.state()["message"]
    assert "model unavailable" in voice.state()["message"]
    assert heard == []
