# encoding:utf-8
"""Regression tests for the silk branch of voice.audio_convert.any_to_mp3.

It used to decode onto the caller's own file and then re-encode from a path that
had not been written yet: the conversion always failed, and the voice file the
caller fell back to had already been overwritten with wav bytes.
"""
import os
import sys
import tempfile
import unittest
import wave
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import voice.audio_convert as audio_convert


class TestGetPcmFromWav(unittest.TestCase):
    """get_pcm_from_wav runs on every Ali and Baidu transcription.

    It used to drop the wave reader without closing it, so each request left a
    file handle open for as long as the process lived.
    """

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="pcm-wav-")
        self.addCleanup(self._tmp.cleanup)
        self.wav_path = os.path.join(self._tmp.name, "voice.wav")
        with wave.open(self.wav_path, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(16000)
            w.writeframes(b"\x00\x01" * 1600)

    def test_returns_the_pcm_frames(self):
        pcm = audio_convert.get_pcm_from_wav(self.wav_path)
        self.assertEqual(pcm, b"\x00\x01" * 1600)

    def test_closes_the_wave_handle(self):
        closed = []
        # Holding the handle keeps Wave_read.__del__ (which closes again) from
        # firing mid-test when the garbage collector frees the spy's cycle.
        opened = []
        real_open = wave.open

        def spy_open(*args, **kwargs):
            handle = real_open(*args, **kwargs)
            opened.append(handle)
            real_close = handle.close

            def close():
                closed.append(True)
                real_close()

            handle.close = close
            return handle

        with patch.object(audio_convert.wave, "open", spy_open):
            audio_convert.get_pcm_from_wav(self.wav_path)

        self.assertEqual(
            closed, [True], "wave handle left open after get_pcm_from_wav returned"
        )

    def test_closes_the_handle_on_a_read_error(self):
        """A read failure must not leave the handle open either."""
        closed = []
        opened = []
        real_open = wave.open

        def spy_open(*args, **kwargs):
            handle = real_open(*args, **kwargs)
            opened.append(handle)
            real_close = handle.close

            def close():
                closed.append(True)
                real_close()

            handle.close = close
            handle.getnframes = lambda: (_ for _ in ()).throw(OSError("boom"))
            return handle

        with patch.object(audio_convert.wave, "open", spy_open):
            with self.assertRaises(OSError):
                audio_convert.get_pcm_from_wav(self.wav_path)

        self.assertEqual(closed, [True], "wave handle left open when the read raised")


class TestAnyToWavSilkWithoutPydub(unittest.TestCase):
    """Silk decodes with pysilk alone, so pydub/ffmpeg must not be required."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="audio-convert-")
        self.addCleanup(self._tmp.cleanup)
        self.src = os.path.join(self._tmp.name, "wx_1.silk")
        self.dst = os.path.join(self._tmp.name, "wx_1.wav")
        with open(self.src, "wb") as f:
            f.write(b"SILK")

    def test_silk_converts_when_pydub_is_missing(self):
        pysilk = SimpleNamespace(
            decode_file=lambda path, to_wav=False, sample_rate=None: b"RIFF-wav"
        )
        with patch.object(audio_convert, "_pydub_available", False), patch.object(
            audio_convert, "pysilk", pysilk, create=True
        ):
            audio_convert.any_to_wav(self.src, self.dst)
        with open(self.dst, "rb") as f:
            self.assertEqual(f.read(), b"RIFF-wav")

    def test_silk_decodes_at_the_rate_speech_recognition_expects(self):
        """Baidu, Ali and Xunfei get the PCM alone and are told it is 16 kHz."""
        rates = []

        def decode_file(path, to_wav=False, sample_rate=None):
            rates.append(sample_rate)
            return b"RIFF-wav"

        with patch.object(audio_convert, "pysilk", SimpleNamespace(decode_file=decode_file), create=True):
            audio_convert.any_to_wav(self.src, self.dst)
        self.assertEqual(rates, [16000])

    @unittest.skipUnless(
        getattr(getattr(audio_convert, "pysilk", None), "decode_file", None),
        "needs pysilk-mod (requirements-optional.txt)",
    )
    def test_real_pysilk_round_trip(self):
        """Guards the pysilk API itself, which the stubbed tests cannot see."""
        pcm = b"\x00\x10\x00\xf0" * 12000
        with open(self.src, "wb") as f:
            f.write(audio_convert.pysilk.encode(pcm, data_rate=24000, sample_rate=24000))
        with patch.object(audio_convert, "_pydub_available", False):
            audio_convert.any_to_wav(self.src, self.dst)
        with wave.open(self.dst, "rb") as w:
            self.assertEqual(w.getframerate(), 16000)
            # One second of audio, give or take the codec's 20 ms frames.
            self.assertAlmostEqual(w.getnframes(), 16000, delta=1600)

    def test_other_formats_still_require_pydub(self):
        mp3 = os.path.join(self._tmp.name, "a.mp3")
        open(mp3, "wb").close()
        with patch.object(audio_convert, "_pydub_available", False):
            with self.assertRaises(ImportError):
                audio_convert.any_to_wav(mp3, self.dst)


class _FakeSegment:
    """Minimal stand-in for pydub's AudioSegment."""

    def export(self, out_path, format=None):
        with open(out_path, "wb") as f:
            f.write(b"mp3-bytes")


class TestAnyToMp3Silk(unittest.TestCase):
    SILK_BYTES = b"SILK" + b"\x02\x00" * 8
    DECODED_WAV = b"RIFF" + b"\x00" * 44

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="audio-convert-")
        self.addCleanup(self._tmp.cleanup)
        self.src = os.path.join(self._tmp.name, "wx_1.silk")
        self.dst = os.path.join(self._tmp.name, "wx_1.mp3")
        with open(self.src, "wb") as f:
            f.write(self.SILK_BYTES)
        # pydub is an optional extra (requirements-optional.txt).
        guard = patch.object(audio_convert, "_pydub_available", True)
        guard.start()
        self.addCleanup(guard.stop)

    def _convert(self):
        """Convert and report what AudioSegment.from_file was handed.

        Each entry is (path, existed): a reader can only open a path that is
        already on disk. pysilk is an optional native dependency, so its
        decoder is stubbed -- sil_to_wav itself still does real file I/O.
        """
        reads = []

        def from_file(path, *args, **kwargs):
            reads.append((path, os.path.exists(path)))
            if not os.path.exists(path):
                raise FileNotFoundError(path)
            return _FakeSegment()

        pysilk = SimpleNamespace(
            decode_file=lambda path, to_wav=False, sample_rate=None: self.DECODED_WAV
        )
        segment = SimpleNamespace(from_file=from_file)
        with patch.object(audio_convert, "pysilk", pysilk, create=True), patch.object(
            audio_convert, "AudioSegment", segment
        ):
            audio_convert.any_to_mp3(self.src, self.dst)
        return reads

    def test_source_voice_file_is_left_untouched(self):
        self._convert()
        with open(self.src, "rb") as f:
            self.assertEqual(f.read(), self.SILK_BYTES)

    def test_decoded_audio_is_read_from_a_file_that_exists(self):
        reads = self._convert()
        self.assertEqual(len(reads), 1)
        path, existed = reads[0]
        self.assertTrue(existed, f"{path} was read before it existed")
        self.assertTrue(path.endswith(".wav"), path)

    def test_mp3_is_written_and_the_scratch_wav_is_removed(self):
        reads = self._convert()
        with open(self.dst, "rb") as f:
            self.assertEqual(f.read(), b"mp3-bytes")
        self.assertFalse(os.path.exists(reads[0][0]), "scratch wav left behind")
