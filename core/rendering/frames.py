"""Render-local helpers for 1080p Shorts. No global frame or episode caches."""
from time import perf_counter

import numpy as np


class TransitionPreview:
    """Cache only the incoming first frame, never a moving transition frame."""

    def __init__(self):
        self.key = self.frame = None

    def sample(self, key, progress, sampler, *args):
        if progress != 0:
            return sampler(*args)
        if self.key != key or self.frame is None:
            self.frame = sampler(*args)
            self.key = key
        return self.frame


class PreparedOverlay:
    """Precompute an immutable color tile and reuse a float32 blending buffer."""

    def __init__(self, image, *, bgra=False, opacity=1.0):
        alpha = image[:, :, 3:4].astype(np.float32) / 255.0 * opacity
        colors = image[:, :, :3] if bgra else image[:, :, 2::-1]
        self.foreground = colors.astype(np.float32) * alpha
        self.inverse = np.repeat(1.0 - alpha, 3, axis=2)
        self.buffer = np.empty_like(self.foreground)

    def draw(self, frame, x, y):
        h, w = self.foreground.shape[:2]
        left, top = max(0, x), max(0, y)
        right, bottom = min(frame.shape[1], x + w), min(frame.shape[0], y + h)
        if right <= left or bottom <= top:
            return
        tile = np.s_[top-y:bottom-y, left-x:right-x]
        roi = frame[top:bottom, left:right]
        buf = self.buffer[tile]
        np.multiply(roi, self.inverse[tile], out=buf)
        np.add(buf, self.foreground[tile], out=buf)
        roi[:] = buf


class FrameWriter:
    """Accumulate backpressure time without logging each frame."""

    def __init__(self, stream):
        self.stream = stream
        self.seconds = 0.0

    def write(self, frame):
        start = perf_counter()
        self.stream.write(np.ascontiguousarray(frame))
        self.seconds += perf_counter() - start


def short_encoder(width, height, fps, audio, output, *, normalize=False):
    """Keep channel-specific audio processing and identical x264 quality settings."""
    filters = "scale=out_color_matrix=bt709:out_range=tv"
    extra = []
    if normalize:
        extra = ["-x264-params", "colorprim=bt709:transfer=bt709:colormatrix=bt709:range=tv",
                 "-af", "loudnorm=I=-14:TP=-1.5:LRA=7"]
    else:
        filters += ",format=yuv420p"
    return [
        "ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-nostats",
        "-f", "rawvideo", "-vcodec", "rawvideo", "-pix_fmt", "bgr24",
        "-s", f"{width}x{height}", "-r", str(fps), "-i", "pipe:0", "-i", str(audio),
        "-map", "0:v:0", "-map", "1:a:0", "-vf", filters,
        "-c:v", "libx264", "-preset", "medium", "-crf", "21", "-tune", "animation",
        "-profile:v", "high", "-pix_fmt", "yuv420p", "-colorspace", "bt709",
        "-color_primaries", "bt709", "-color_trc", "bt709", "-color_range", "tv",
        *extra, "-c:a", "aac", "-b:a", "128k", "-ar", "44100", "-shortest",
        "-movflags", "+faststart", str(output),
    ]
