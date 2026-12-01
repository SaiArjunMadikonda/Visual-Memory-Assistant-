"""Extract a short, silent, browser-playable clip from locally retained footage."""
import io
from fractions import Fraction

import av
import numpy as np


class BlobReader:
    """Expose SQLite's seekable BLOB with the file seek return value PyAV expects."""

    def __init__(self, blob):
        self.blob = blob

    def read(self, size):
        return self.blob.read(size)

    def seek(self, offset, whence=0):
        self.blob.seek(offset, whence)
        return self.blob.tell()

    def tell(self):
        return self.blob.tell()


def sized_frame(frame):
    scale = min(1, 640 / max(frame.width, frame.height))
    width, height = (max(2, round(n * scale / 2) * 2) for n in (frame.width, frame.height))
    rotation = getattr(frame, "rotation", 0) or 0
    if rotation % 90 == 0 and rotation % 360:
        rgb = frame.reformat(width, height, "rgb24").to_ndarray()
        frame = av.VideoFrame.from_ndarray(np.ascontiguousarray(np.rot90(rgb, int(rotation // 90))), "rgb24")
        return frame.reformat(format="yuv420p")
    return frame.reformat(width, height, "yuv420p")


def make_clip(blob, fmt, first_pts, start_ms, end_ms):
    rate = 12
    start, end = Fraction(start_ms, 1000), Fraction(end_ms, 1000)
    data = io.BytesIO()
    with av.open(BlobReader(blob), format=fmt, options={"protocol_whitelist": "file"}) as source:
        track = source.streams.video[0]
        origin = first_pts * track.time_base
        if start_ms:
            try:
                source.seek(first_pts + int(start / track.time_base), stream=track, backward=True)
            except av.error.FFmpegError:
                # Some accepted containers have no seek index. Decode from their first frame.
                blob.seek(0)
                with av.open(BlobReader(blob), format=fmt, options={"protocol_whitelist": "file"}) as linear:
                    return encode_window(linear, linear.streams.video[0], origin, start, end, rate, data)
        return encode_window(source, track, origin, start, end, rate, data)


def encode_window(source, track, origin, start, end, rate, data):
    with av.open(data, mode="w", format="mp4") as output:
        stream = output.add_stream("libx264", rate=rate)
        stream.options = {"preset": "veryfast", "tune": "zerolatency"}
        # Millisecond recording boundaries and the output cadence both fit this clock exactly.
        clock = Fraction(1, rate * 1000)
        stream.codec_context.time_base = clock
        tick, held, converted = 0, None, None

        def mux(packets):
            for packet in packets:
                remaining = end - start - packet.pts * packet.time_base
                packet.duration = round(min(Fraction(1, rate), remaining) / packet.time_base)
                output.mux(packet)

        def emit_until(stop):
            nonlocal tick, converted
            while start + Fraction(tick, rate) < stop:
                if converted is None:
                    converted = sized_frame(held)
                    if tick == 0:
                        stream.width, stream.height = converted.width, converted.height
                        stream.pix_fmt = "yuv420p"
                converted.pts, converted.time_base = tick * 1000, clock
                mux(stream.encode(converted))
                tick += 1

        for frame in source.decode(track):
            timestamp = frame.pts * frame.time_base - origin
            if held is not None:
                emit_until(min(end, timestamp))
            if timestamp >= end:
                break
            held, converted = frame, None
        if held is None:
            raise ValueError("The replay has no video frames in this interval.")
        emit_until(end)
        mux(stream.encode())
    return data.getvalue()
