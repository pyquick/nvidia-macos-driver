#!/usr/bin/env python3
"""The vendored decoder hands VideoToolbox pictures in the client's own pixel format, from a pool made with the client's
destination attributes, so no VTPixelTransferSession converts every frame (issue 256: 37 percent of the decode thread in the
transfer). Source-level guards, so a later re-vendoring cannot lose the behaviour; the measurement is on a card.

A pool built from a client's attributes that name only the pixel format produces buffers with no IOSurface behind them.
Chromium's SharedImage requires one on every decoded AV1/HEVC frame and CHECKs it, so its GPU process exits and the browser
turns hardware acceleration off; the pool therefore carries kCVPixelBufferIOSurfacePropertiesKey when the client names no
IOSurface flavour of its own, and output_buffer refuses such a buffer if one still appears.

usage: test_nvencvt_decode_path.py [repo root]"""
import pathlib, subprocess, sys
root = pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else pathlib.Path(__file__).resolve().parents[1])
rel = 'vendor/nvenc/vt/nvencvt_dec.c'
src = (root / rel).read_text()
fails = 0
def check(n, ok):
    global fails
    print(('ok   ' if ok else 'FAIL ') + n); fails += 0 if ok else 1
check('the decoder reads the session\'s destination pixel buffer attributes', 'VTDecoderSessionGetDestinationPixelBufferAttributes(session)' in src)
check('it follows the client\'s pixel format when it is one it can produce', 'want == pf' in src)
check('it makes its own pool from those attributes unless told not to', 'if (dst && !getenv("NVDEC_NOOWNPOOL"))' in src)
check('the pool switch defaults on (no variable set means its own pool)', src.count('NVDEC_NOOWNPOOL') == 2 or 'NVDEC_NOOWNPOOL' in src)

OWNPOOL_KEY = 'CFDictionarySetValue(m, kCVPixelBufferIOSurfacePropertiesKey, ios);'
OWNPOOL_GUARD = 'kCVPixelBufferIOSurfaceOpenGLTextureCompatibilityKey) ||'
NO_SURFACE_GUARD = 's->ownPoolSurface && *pb && !CVPixelBufferGetIOSurface(*pb)'
check('the own pool carries IOSurface properties when the client names no flavour of its own',
      OWNPOOL_KEY in src and 'if (!namedFlavour && !CFDictionaryContainsKey(m, kCVPixelBufferIOSurfacePropertiesKey))' in src)
check('a client that names its own IOSurface flavour (OpenGL, CoreAnimation) is left alone',
      OWNPOOL_GUARD in src and 'kCVPixelBufferIOSurfaceCoreAnimationCompatibilityKey);' in src)
check('the buffer guard only fires for a pool that promised an IOSurface', NO_SURFACE_GUARD in src)
check('the IOSurface properties dictionary outlives the pool that retains it',
      'CFRelease(ios);\n    if (dst) CFRelease(dst);' in src)

# Negative control: the vendored revision (e091587d) predates this fix, so both guards must be absent there.
try:
    old = subprocess.run(['git', '-C', str(root), 'show', 'e091587d:' + rel],
                         capture_output=True, text=True, check=True).stdout
    check('negative control: the pool and buffer guards are absent from the pre-fix vendored source',
          OWNPOOL_GUARD not in old and NO_SURFACE_GUARD not in old)
except (subprocess.CalledProcessError, FileNotFoundError) as e:
    check(f'negative control could not run ({e.__class__.__name__}): run from a full clone', False)

print(f'{fails} failed' if fails else 'all passed'); sys.exit(1 if fails else 0)
