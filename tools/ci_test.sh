#!/usr/bin/env bash
# Run from a clean repository root with ffmpeg and ffprobe on PATH.
set -euo pipefail
variant=${1:-native}
depth=all
flags=(--enable-pic --enable-static --enable-shared --disable-ffms --disable-gpac)
tests=(.)
targets=(all)

# Older config.guess versions report Apple Silicon as 32-bit ARM.
if [[ $(uname -sm) == 'Darwin arm64' ]]; then
    flags+=(--host=aarch64-apple-darwin)
fi
case "$variant" in
    native) ;;
    8-bit|10-bit) depth=${variant%-bit} ;;
    asan)
        # This CLI predates x264_param_cleanup and retains filename options.
        # Keep leak detection enabled; check reconstruction in the other jobs.
        tests+=(--no-dump)
        export CC=clang
        flags+=(--disable-asm --disable-opencl --enable-debug
                --extra-cflags='-O1 -fsanitize=address' --extra-ldflags=-fsanitize=address)
        ;;
    media)
        export PKG_CONFIG_LIBDIR="${RUNNER_TEMP:?}/media/lib/pkgconfig"
        tests+=(--media)
        ;;
    *) echo "Unknown build variant: $variant" >&2; exit 1 ;;
esac
if [[ $variant != media ]]; then
    flags+=(--disable-lavf --disable-swscale --disable-lsmash)
fi
if [[ $variant != asan ]]; then
    targets+=(checkasm)
fi
if [[ $depth != 10 ]]; then
    targets+=(example)
fi

mkdir build
cd build
../configure "${flags[@]}" --bit-depth="$depth"
if [[ $variant == media ]]; then
    grep -qx '#define HAVE_LAVF 1' config.h
    grep -qx '#define HAVE_LSMASH 1' config.h
fi
make -j"$(getconf _NPROCESSORS_ONLN)" "${targets[@]}"
./x264 --version
if [[ $variant != asan ]]; then
    if [[ $depth != 10 ]]; then ./checkasm8; fi
    if [[ $depth != 8 ]]; then ./checkasm10; fi
fi
python3 ../tools/ci_encode.py --depth "$depth" "${tests[@]}"
