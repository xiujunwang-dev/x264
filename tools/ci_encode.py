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


def test_depth(build, depth, media):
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
            recon = Path(name + '.yuv')
            run(*base, '--threads', str(threads), *options, '--dump-yuv', recon,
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
        for transform in ('--no-8x8dct', '--8x8dct'):
            encode('low-latency-' + transform[2:], '--preset', 'veryfast', '--tune', 'zerolatency',
                   '--sliced-threads', '--no-cabac', transform, '--crf', '24', threads=3)
        encode('vbv', '--bitrate', '240', '--vbv-maxrate', '300', '--vbv-bufsize', '300',
               '--nal-hrd', 'vbr', '--aud')
        # Repeated filenames must use the last value without retaining earlier copies.
        Path('matrix.cfg').write_text('INTRA4X4_LUMA = 0\n')
        encode('zones', '--zones', '0,11,q=20/12,23,b=0.8', '--opencl-clbin', 'cache.bin',
               '--cqm', 'unused.cfg', '--cqmfile=matrix.cfg', '--dump-yuv=unused.yuv')
        stats = Path(f'pass-{depth}.log')
        abr = ['--preset', 'medium', '--bitrate', '240', '--stats', 'unused.log', f'--stats={stats}']
        run(*base, '--threads', '2', *abr, '--pass', '1', '-o', os.devnull, *raw)
        if not stats.stat().st_size or Path('unused.log').exists() or Path('unused.yuv').exists():
            raise ValueError('incorrect output path for repeated --stats or --dump-yuv')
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
    args = parser.parse_args()
    build = args.build.resolve()
    with tempfile.TemporaryDirectory() as tmp:
        os.chdir(tmp)
        # A parse error must still return the CLI's normal exit status, not a sanitizer failure.
        invalid = subprocess.run([build / 'x264', '--dump-yuv=discard.yuv', '--stats', 'discard.log',
                                  '--cqm', 'jvt', '--crf', 'invalid'], stderr=subprocess.PIPE)
        if invalid.returncode != 255 or b'invalid argument: crf' not in invalid.stderr:
            raise RuntimeError(f'unexpected option failure ({invalid.returncode}): {invalid.stderr!r}')
        for depth in ([8, 10] if args.depth == 'all' else [int(args.depth)]):
            test_depth(build, depth, args.media)


if __name__ == '__main__':
    main()
