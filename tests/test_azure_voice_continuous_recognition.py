"""Azure speech-to-text must return every utterance of a voice message, not only
the part before the first pause.

The Azure SDK and ``langid`` are not in ``requirements.txt``, so both are stubbed
while the module under test is imported.
"""

import importlib
import sys
import types
from types import SimpleNamespace

import pytest

from bridge.reply import ReplyType

REASONS = SimpleNamespace(RecognizedSpeech="recognized", NoMatch="no_match", Canceled="canceled")
CANCELLATIONS = SimpleNamespace(Error="error", EndOfStream="end_of_stream")


def _phrase(text):
    return SimpleNamespace(reason=REASONS.RecognizedSpeech, text=text, cancellation_details=None)


NO_MATCH = SimpleNamespace(reason=REASONS.NoMatch, text="", cancellation_details=None)


class _Signal:
    def __init__(self):
        self.callbacks = []

    def connect(self, callback):
        self.callbacks.append(callback)

    def fire(self, **event):
        for callback in self.callbacks:
            callback(SimpleNamespace(**event))


class _Recognizer:
    """Replays ``results`` the way the SDK does: one per call for single-shot
    recognition, all of them followed by a cancellation for continuous mode."""

    results = []
    cancellation = None  # None: the service never finishes
    stopped = 0

    def __init__(self, speech_config=None, audio_config=None):
        self.recognized, self.canceled, self.session_stopped = _Signal(), _Signal(), _Signal()

    def recognize_once(self):
        if self.results:
            return self.results[0]
        return SimpleNamespace(reason=REASONS.Canceled, text="", cancellation_details=self.cancellation)

    def start_continuous_recognition(self):
        for result in self.results:
            self.recognized.fire(result=result)
        if self.cancellation:
            self.canceled.fire(cancellation_details=self.cancellation)
            self.session_stopped.fire()

    def stop_continuous_recognition(self):
        type(self).stopped += 1


@pytest.fixture
def recognize(monkeypatch):
    speech = types.ModuleType("azure.cognitiveservices.speech")
    speech.AudioConfig = lambda filename: filename
    speech.ResultReason = REASONS
    speech.CancellationReason = CANCELLATIONS
    services = types.ModuleType("azure.cognitiveservices")
    services.speech = speech
    azure = types.ModuleType("azure")
    azure.cognitiveservices = services
    langid = types.ModuleType("langid")
    langid.classify = lambda text: ("zh", 0)
    for module in (azure, services, speech, langid):
        monkeypatch.setitem(sys.modules, module.__name__, module)
    monkeypatch.delitem(sys.modules, "voice.azure.azure_voice", raising=False)
    azure_voice = importlib.import_module("voice.azure.azure_voice")
    monkeypatch.setattr(azure_voice, "RECOGNITION_TIMEOUT", 0.05, raising=False)

    def run(results, reason=CANCELLATIONS.EndOfStream, language="zh-CN"):
        cancellation = reason and SimpleNamespace(reason=reason, error_details="details")
        speech.SpeechRecognizer = type("Recognizer", (_Recognizer,), {"results": results, "cancellation": cancellation})
        # Skip __init__: it writes the provider's config.json inside the repo.
        voice = azure_voice.AzureVoice.__new__(azure_voice.AzureVoice)
        voice.speech_config = SimpleNamespace(speech_recognition_language=language)
        reply = voice.voiceToText("voice.wav")
        return reply, speech.SpeechRecognizer

    yield run
    # Do not leave the module bound to the stubs for other tests.
    sys.modules.pop("voice.azure.azure_voice", None)


@pytest.mark.parametrize(
    "language, phrases, expected",
    [
        ("zh-CN", ["打开客厅的灯。", "然后关掉空调。"], "打开客厅的灯。然后关掉空调。"),
        ("en-US", ["Turn on the light.", "Then stop the fan."], "Turn on the light. Then stop the fan."),
    ],
)
def test_all_utterances_are_returned(recognize, language, phrases, expected):
    reply, recognizer = recognize([_phrase(p) for p in phrases], language=language)

    assert (reply.type, reply.content) == (ReplyType.TEXT, expected)
    assert recognizer.stopped == 1


def test_silence_between_utterances_is_skipped(recognize):
    reply, _ = recognize([NO_MATCH, _phrase("你好。"), NO_MATCH, _phrase("再见。")])

    assert (reply.type, reply.content) == (ReplyType.TEXT, "你好。再见。")


@pytest.mark.parametrize(
    "results, reason",
    [
        ([], CANCELLATIONS.Error),
        ([_phrase("你好。")], CANCELLATIONS.Error),  # connection lost half way
        ([NO_MATCH], CANCELLATIONS.EndOfStream),
        ([_phrase("你好。")], None),  # never finishes
    ],
)
def test_failed_recognition_returns_error(recognize, results, reason):
    reply, _ = recognize(results, reason)

    assert reply.type == ReplyType.ERROR
