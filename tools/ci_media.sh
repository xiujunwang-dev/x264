#!/usr/bin/env bash
# Build just the optional input and output dependencies used by the media job.
set -euo pipefail
prefix=$1
mkdir -p "$prefix"
cd "$prefix"
jobs=$(getconf _NPROCESSORS_ONLN)

# This revision of input/lavf.c still uses av_register_all(), removed in FFmpeg 5.
curl -fsSL --retry 3 https://ffmpeg.org/releases/ffmpeg-4.4.6.tar.xz -o ffmpeg.tar.xz
curl -fsSL --retry 3 https://codeload.github.com/l-smash/l-smash/tar.gz/refs/tags/v2.14.5 -o lsmash.tar.gz
sha256sum -c - <<'EOF'
2290461f467c08ab801731ed412d8e724a5511d6c33173654bd9c1d2e25d0617  ffmpeg.tar.xz
e6f7c31de684f4b89ee27e5cd6262bf96f2a5b117ba938d2d606cf6220f05935  lsmash.tar.gz
EOF

tar xf ffmpeg.tar.xz
cd ffmpeg-4.4.6
./configure --prefix="$prefix" --enable-pic --disable-autodetect --disable-asm \
    --disable-programs --disable-doc --disable-debug --disable-avdevice --disable-avfilter \
    --disable-network --disable-everything --enable-demuxer=yuv4mpegpipe \
    --enable-decoder=rawvideo --enable-protocol=file
make -j"$jobs" install

cd "$prefix"
tar xf lsmash.tar.gz
cd l-smash-2.14.5
./configure --prefix="$prefix"
make -j"$jobs" install-lib
