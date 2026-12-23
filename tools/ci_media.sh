#!/usr/bin/env bash
# Build a minimal decoder on macOS or optional input/output libraries on Ubuntu.
set -euo pipefail
prefix=$1
mkdir -p "$prefix"
cd "$prefix"
jobs=$(getconf _NPROCESSORS_ONLN)

fetch() {
    curl -fsSL --retry 3 --connect-timeout 15 --max-time 120 "$1" -o "$2"
    echo "$3  $2" | shasum -a 256 -c -
}

# This revision of input/lavf.c still uses av_register_all(), removed in FFmpeg 5.
fetch https://ffmpeg.org/releases/ffmpeg-4.4.6.tar.xz ffmpeg.tar.xz \
    2290461f467c08ab801731ed412d8e724a5511d6c33173654bd9c1d2e25d0617
tar xf ffmpeg.tar.xz
cd ffmpeg-4.4.6
flags=(--prefix="$prefix" --enable-pic --disable-autodetect --disable-asm
       --disable-doc --disable-debug --disable-network --disable-everything)
if [[ $(uname) == Darwin ]]; then
    # Avoid building the full Homebrew dependency tree on Intel runners.
    ./configure "${flags[@]}" --disable-ffplay --enable-indev=lavfi \
        --enable-filter=testsrc2,format,scale --enable-protocol=file,pipe \
        --enable-demuxer=h264,matroska,mov,rawvideo,yuv4mpegpipe --enable-parser=h264 \
        --enable-decoder=h264,rawvideo,wrapped_avframe --enable-muxer=rawvideo,yuv4mpegpipe \
        --enable-encoder=rawvideo,wrapped_avframe
    make -j"$jobs" ffmpeg ffprobe
    mkdir -p "$prefix/bin"
    cp ffmpeg ffprobe "$prefix/bin/"
    if [[ $(uname -m) == x86_64 ]]; then
        fetch https://www.nasm.us/pub/nasm/releasebuilds/2.16.03/macosx/nasm-2.16.03-macosx.zip nasm.zip \
            0d29bcd8a5fc617333f4549c7c1f93d1866a4a0915c40359e0a8585bb1a5aa75
        unzip -j nasm.zip nasm-2.16.03/nasm -d "$prefix/bin"
    fi
else
    ./configure "${flags[@]}" --disable-programs --disable-avdevice --disable-avfilter \
        --enable-demuxer=yuv4mpegpipe --enable-decoder=rawvideo --enable-protocol=file
    make -j"$jobs" install
    cd "$prefix"
    fetch https://codeload.github.com/l-smash/l-smash/tar.gz/refs/tags/v2.14.5 lsmash.tar.gz \
        e6f7c31de684f4b89ee27e5cd6262bf96f2a5b117ba938d2d606cf6220f05935
    tar xf lsmash.tar.gz
    cd l-smash-2.14.5
    ./configure --prefix="$prefix"
    make -j"$jobs" install-lib
fi
