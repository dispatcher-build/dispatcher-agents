import sys
from fractions import Fraction
import av


def export(source, target, second):
    start = max(0, second - 15)
    stop = second + 5
    with (
        av.open(source) as src,
        av.open(target, "w", format="mp4", options={"movflags": "+faststart"}) as dst,
    ):
        video = dst.add_stream("libx264", rate=30)
        video.codec_context.width = 1280
        video.codec_context.height = 720
        video.codec_context.pix_fmt = "yuv420p"
        video.codec_context.options = {"preset": "veryfast", "crf": "19"}
        audio = dst.add_stream("aac", rate=48000)
        audio.codec_context.layout = "stereo"
        audio.codec_context.bit_rate = 160000
        last = -1
        pending = []
        next_sample = 0

        def encode(packet):
            nonlocal last, next_sample
            for frame in packet.decode():
                if frame.time is None or frame.time < start or frame.time >= stop:
                    continue
                stamp = frame.time - start
                if isinstance(frame, av.VideoFrame):
                    tick = round(stamp * 30)
                    if tick <= last:
                        continue
                    last = tick
                    frame.pts = tick
                    frame.time_base = Fraction(1, 30)
                    encoder = video
                else:
                    frame.pts = max(next_sample, round(stamp * frame.sample_rate))
                    next_sample = frame.pts + frame.samples
                    frame.time_base = Fraction(1, frame.sample_rate)
                    encoder = audio
                dst.mux(encoder.encode(frame))

        for packet in src.demux():
            if packet.pts is None:
                continue
            at = float(packet.pts * packet.time_base)
            if at > stop + 1:
                break
            if at < start:
                if packet.stream.type == "video" and packet.is_keyframe:
                    pending.clear()
                pending.append(packet)
                continue
            for item in pending:
                encode(item)
            pending.clear()
            encode(packet)
        if last == -1:
            raise ValueError("No video")
        for encoder in (video, audio):
            dst.mux(encoder.encode(None))


if __name__ == "__main__":
    export(sys.argv[1], sys.argv[2], int(sys.argv[3]))
