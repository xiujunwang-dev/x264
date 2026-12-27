#!/usr/bin/env python3
"""Exercise a local x264 build against the independent FFmpeg H.264 decoder."""

import argparse
import json
import os
from pathlib import Path
import subprocess
import tempfile


WIDTH, HEIGHT = 192, 112
SIZE = f'{WIDTH}x{HEIGHT}'
FRAMES = 48


def run(*args, **kwargs):
    return subprocess.run(args, check=True, **kwargs)


def ffmpeg(*args):
    run('ffmpeg', '-nostdin', '-v', 'error', '-xerror', '-y', *args)


def verify(stream, fmt, recon=None, width=WIDTH, height=HEIGHT, frames=FRAMES):
    probe = run('ffprobe', '-v', 'error', '-select_streams', 'v:0',
                '-count_frames', '-show_entries', 'stream=codec_name,width,height,pix_fmt,nb_read_frames',
                '-of', 'json', stream, stdout=subprocess.PIPE)
    info, = json.loads(probe.stdout)['streams']
    if (info['codec_name'] != 'h264' or info['pix_fmt'] != fmt or
            (info['width'], info['height']) != (width, height) or
            int(info['nb_read_frames']) != frames):
        raise ValueError(f'{stream}: unexpected stream properties: {info}')
    decoded = Path('decoded.yuv')
    ffmpeg('-err_detect', 'explode', '-i', stream, '-vsync', '0', '-f', 'rawvideo', decoded)
    if recon and (not recon.stat().st_size or decoded.read_bytes() != recon.read_bytes()):
        raise ValueError(f'{stream}: decoded pixels differ from encoder reconstruction')
    return decoded


def test_frame_feedback(base, raw, fmt):
    # Compare the entire Annex B stream, including the version SEI. A one-frame
    # encode reaches the inline submission and retirement paths during flush.
    opts = ['--preset', 'veryslow', '--subme', '10', '--me', 'umh', '--bframes', '8',
            '--b-adapt', '2', '--direct', 'auto', '--aq-mode', '2', '--aq-strength', '0.8',
            '--psy-rd', '1.0:0.15', '--crf', '30.8', '--vbv-maxrate', '2500',
            '--vbv-bufsize', '5000']
    for n in (1, 2, 3, 4, 7, 8, 9, 10, 11, 12, FRAMES):
        print(f'{fmt}: frame feedback, {n} frames', flush=True)
        expected = None
        workers = (1, 2, 3, 4, 8, 12, 16, 24, 31, 32, 33, 128, 'auto') if n == FRAMES else (1, 4)
        for count in workers:
            stream = Path('feedback.h264')
            # Force an initial B group to check the feedback point as well as determinism.
            startup = ['--verbose', '--b-adapt', '0', '--scenecut', '0'] if n == 12 else []
            result = subprocess.run([*base, *opts, *startup, '--frames', str(n), '--threads', str(count),
                                     '-o', stream, *raw], stderr=subprocess.PIPE, timeout=120)
            if result.returncode or b'VBV underflow' in result.stderr:
                raise ValueError(f'{fmt}: {count} workers, exit {result.returncode}: '
                                 + result.stderr.decode(errors='replace'))
            if startup and b'frame window expanded to 8 at coded frame 3\n' not in result.stderr.replace(b'\r', b''):
                raise ValueError('Expected feedback from first B-frame before expansion')
            data = stream.read_bytes()
            if expected is None:
                if b' frame_window=8 ' not in data:
                    raise ValueError('Fixed frame window not enabled')
                verify(stream, fmt, frames=n)
                expected = data
            elif data != expected:
                raise ValueError(f'{fmt}: {n} frames differ with {count} workers')


def test_depth(build, depth, media, dump):
    for chroma in ('420', '422', '444'):
        fmt = f'yuv{chroma}p' + ('10le' if depth == 10 else '')
        source = Path(fmt + '.yuv')
        ffmpeg('-f', 'lavfi', '-i', f'testsrc2=size={SIZE}:rate=24,format={fmt}',
               '-frames:v', str(FRAMES), '-f', 'rawvideo', source)
        raw = ['--input-res', SIZE, '--input-csp', 'i' + chroma,
               '--input-depth', str(depth), '--fps', '24', source]
        base = [build / 'x264', '--no-progress', '--log-level', 'warning',
                '--output-depth', str(depth), '--output-csp', 'i' + chroma]

        def encode(name, *options, threads=2, ext='h264', inputs=raw,
                   lossless=False, dimensions=()):
            print(f'{fmt}: {name}', flush=True)
            stream = Path(name + '.' + ext)
            recon = Path(name + '.yuv') if dump else None
            dump_args = ['--dump-yuv', recon] if recon else []
            run(*base, '--threads', str(threads), *options, *dump_args,
                '-o', stream, *inputs)
            decoded = verify(stream, fmt, recon, *dimensions)
            if lossless and decoded.read_bytes() != source.read_bytes():
                raise ValueError(f'{fmt}: lossless round trip changed pixels')
            return stream

        encode('lossless', '--preset', 'ultrafast', '--qp', '0', lossless=True)
        if chroma != '420':
            encode('intra', '--preset', 'fast', '--keyint', '1', '--qp', '28')
            continue

        ffmpeg('-f', 'rawvideo', '-pixel_format', fmt, '-video_size', SIZE,
               '-framerate', '24', '-i', source, '-strict', '-1', 'input.y4m')
        encode('crf', '--preset', 'slow', '--tune', 'film', '--crf', '21',
               '--bframes', '3', '--keyint', '24', inputs=['input.y4m'], ext='mkv')
        encode('low-latency', '--preset', 'veryfast', '--tune', 'zerolatency',
               '--sliced-threads', '--no-cabac', '--no-8x8dct', '--crf', '24', threads=3)
        test_frame_feedback(base, raw, fmt)
        encode('vbv', '--bitrate', '240', '--vbv-maxrate', '300', '--vbv-bufsize', '300',
               '--nal-hrd', 'vbr', '--aud')
        abr = ['--preset', 'medium', '--bitrate', '240']
        run(*base, '--threads', '2', *abr, '--pass', '1', '-o', os.devnull, *raw)
        encode('two-pass', *abr, '--pass', '2')
        opts = ['--cpu-independent', '--crf', '23']
        native = encode('native', *opts, threads=1)
        scalar = encode('scalar', *opts, '--no-asm', threads=1)
        if native.read_bytes() != scalar.read_bytes():
            raise ValueError(f'{fmt}: CPU-independent bitstreams differ')
        if media:
            encode('mp4', '--demuxer', 'lavf', '--crf', '23', inputs=['input.y4m'], ext='mp4')
        if depth == 8:
            print('libx264 API example', flush=True)
            with source.open('rb') as src, open('example.h264', 'wb') as dst:
                run(build / 'example', SIZE, stdin=src, stdout=dst)
            verify('example.h264', fmt)

            print('720p input, cropped frame edges and open GOP', flush=True)
            ffmpeg('-f', 'lavfi', '-i', 'testsrc2=size=1280x720:rate=30',
                   '-frames:v', '24', 'hd.y4m')
            encode('hd', '--preset', 'veryfast', '--keyint', '10', '--open-gop',
                   '--vf', 'crop:2,2,2,2', threads=4, inputs=['hd.y4m'],
                   dimensions=(1276, 716, 24))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('build', type=Path, help='directory containing x264 and example')
    parser.add_argument('--depth', choices=['8', '10', 'all'], default='all')
    parser.add_argument('--media', action='store_true', help='require lavf input and MP4 output')
    parser.add_argument('--no-dump', action='store_true', help='decode without --dump-yuv comparison')
    args = parser.parse_args()
    build = args.build.resolve()
    with tempfile.TemporaryDirectory() as tmp:
        os.chdir(tmp)
        for depth in ([8, 10] if args.depth == 'all' else [int(args.depth)]):
            test_depth(build, depth, args.media, not args.no_dump)


if __name__ == '__main__':
    main()
