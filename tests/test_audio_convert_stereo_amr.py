"""AMR holds one channel, so a stereo voice reply has to be mixed down first.

ffmpeg's AMR encoder refuses stereo input, and the WeCom, DingTalk and WeChat
customer service channels all send voice as AMR: such a reply never arrived.
"""
from types import SimpleNamespace

import voice.audio_convert as audio_convert


class _Audio:
    duration_seconds = 2.0

    def __init__(self, rate=44100, channels=2):
        self.rate = rate
        self.channels = channels

    def set_frame_rate(self, rate):
        return _Audio(rate, self.channels)

    def set_channels(self, channels):
        return _Audio(self.rate, channels)

    def export(self, path, format):
        with open(path, "w") as f:
            f.write(f"{format} {self.rate} {self.channels}")


def test_stereo_is_encoded_as_8khz_mono(tmp_path, monkeypatch):
    monkeypatch.setattr(audio_convert, "_pydub_available", True)
    monkeypatch.setattr(
        audio_convert, "AudioSegment", SimpleNamespace(from_file=lambda path: _Audio())
    )
    target = tmp_path / "reply.amr"

    assert audio_convert.any_to_amr(str(tmp_path / "reply.mp3"), str(target)) == 2000
    assert target.read_text() == "amr 8000 1"
