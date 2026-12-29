"""Video duration probing shared by the channels.

DingTalk's sampleVideo message and Feishu's video upload both need the clip's
duration in milliseconds. ffprobe answers that; when it is missing or fails we
report 0 and the caller keeps its own fallback.
"""

import subprocess
from decimal import Decimal

from common.log import logger


def get_video_duration_ms(file_path: str, timeout: int = 10) -> int:
    """Duration of the video at *file_path* in milliseconds, 0 on any failure."""
    try:
        cmd = [
            'ffprobe',
            '-v', 'error',
            '-show_entries', 'format=duration',
            '-of', 'default=noprint_wrappers=1:nokey=1',
            file_path,
        ]
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        if result.returncode == 0:
            # Binary floats can turn 1.001000 seconds into 1000.999... ms.
            seconds = Decimal(result.stdout.strip())
            if not seconds.is_finite() or seconds < 0:
                return 0
            return int(seconds * 1000)
        logger.warning(f"[MediaDuration] ffprobe failed for {file_path}: {result.stderr}")
        return 0
    except FileNotFoundError:
        logger.warning("[MediaDuration] ffprobe not found; install ffmpeg to probe durations.")
        return 0
    except Exception as e:
        logger.warning(f"[MediaDuration] Failed to get video duration for {file_path}: {e}")
        return 0
