"""
Voice service abstract class
"""


class Voice(object):
    # The raw PCM that textToVoiceStream yields, as (sample_rate, channels,
    # bytes_per_sample); None for a vendor that only answers with a whole clip.
    STREAM_PCM_FORMAT = None

    def voiceToText(self, voice_file):
        """
        Send voice to voice service and get text
        """
        raise NotImplementedError

    def textToVoice(self, text):
        """
        Send text to voice service and get voice
        """
        raise NotImplementedError

    def textToVoiceStream(self, text):
        """
        Yield the clip as raw PCM while it is synthesised, or None when the
        vendor cannot stream it
        """
        return None
