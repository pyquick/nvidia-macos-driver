#!/usr/bin/env python3
"""Exercise the S3 EDID fallback NVRMFB applies in hotplugFire.

The real nvrmEdidValid (kexts/NVRMFB/fb/nvrm-fb-safety.h) and the two functions it gates in kexts/NVRMFB/fb/nvrm-fb.cpp are
lifted out and compiled against a fixture: after a sleep the GPU can report NVIDIA's NVD:0000 placeholder for a display
that never moved, and only a display known from before, connected under the same handle and carrying the placeholder, may
get its validated EDID back. Adapted from xnpty/S3-eDP-Wake-Fix (PolyForm Noncommercial 1.0.0, commit
de9a9244deb974b19242d812a4dd33af8b92932e).
"""
from pathlib import Path
import subprocess
import tempfile

root = Path(__file__).resolve().parents[1]
source = (root / "kexts/NVRMFB/fb/nvrm-fb.cpp").read_text()
safety = (root / "kexts/NVRMFB/fb/nvrm-fb-safety.h").read_text()

edid_logic = source[source.index("static bool nvrmEdidDefault("):
                    source.index("void NVRMNVDAFramebuffer::hotplugFire(", source.index("static bool nvrmEdidDefault("))]
validator = safety[safety.index("static inline bool nvrmEdidValid("):safety.index("static inline bool nvrmEdidSameDisplay(")]

fixture = r'''
#include <cassert>
#include <cstdint>
#include <cstring>
#include <cstdio>

using NvU8 = uint8_t;
using NvU16 = uint16_t;
using NvU32 = uint32_t;
constexpr bool NV_TRUE = true;

struct nvrm_dpy_rec {
    bool internal;
    unsigned handle;
    unsigned edidSize;
    NvU8 edid[2048];
};
struct NvKmsKapiDynamicDisplayParams {
    unsigned handle;
    bool connected, overrideEdid, forceConnected;
    struct { NvU16 bufferSize; NvU8 buffer[2048]; } edid;
};
static void nvu_zero(void *data, size_t size) { std::memset(data, 0, size); }
static void nvu_copy(void *dst, const void *src, size_t size) { std::memcpy(dst, src, size); }

// EDID_VALID

// EDID_RESTORE_PLACEHOLDER

// A whole 128-byte block whose checksum lands on zero.
static void finish_block(NvU8 *b)
{
    NvU8 sum = 0;
    for (unsigned i = 0; i < 127; ++i) sum += b[i];
    b[127] = (NvU8)(0 - sum);
}

// A two-block EDID for a real panel: header, block count 1, its own manufacturer id, both checksums valid.
static nvrm_dpy_rec makePanel(unsigned handle)
{
    nvrm_dpy_rec d{};
    d.handle = handle;
    d.edidSize = 256;
    d.edid[0] = 0x00;
    for (unsigned i = 1; i < 8; ++i) d.edid[i] = 0xff;
    d.edid[7] = 0x00;
    d.edid[8] = 0x06; d.edid[9] = 0xaf;   // not NVD:0000
    d.edid[10] = 0x34; d.edid[11] = 0x12;
    d.edid[126] = 1;                      // one extension block follows
    finish_block(d.edid);
    d.edid[128 + 1] = 0x02;               // extension tag
    d.edid[130] = 0x03;
    finish_block(d.edid + 128);
    return d;
}

// What NVKMS reports for a display after S3: connected, but carrying NVIDIA's NVD:0000 128-byte placeholder.
static NvKmsKapiDynamicDisplayParams placeholder(unsigned handle)
{
    NvKmsKapiDynamicDisplayParams p{};
    p.handle = handle;
    p.connected = true;
    p.edid.bufferSize = 128;
    p.edid.buffer[0] = 0x00;
    for (unsigned i = 1; i < 8; ++i) p.edid.buffer[i] = 0xff;
    p.edid.buffer[7] = 0x00;
    p.edid.buffer[8] = 0x3a; p.edid.buffer[9] = 0xc4;   // NVD, product 0
    p.edid.buffer[10] = 0x00; p.edid.buffer[11] = 0x00;
    finish_block(p.edid.buffer);
    return p;
}

int main() {
    const unsigned kHandle = 0x800;
    const nvrm_dpy_rec panel = makePanel(kHandle);

    // 1. The panel that never moved gets its validated EDID back, and the query is told to use it.
    auto current = placeholder(kHandle);
    assert(nvrmRestoreDisplayEdid(panel, &current));
    assert(current.overrideEdid && current.edid.bufferSize == 256);
    assert(std::memcmp(current.edid.buffer, panel.edid, 256) == 0);
    // ... and running it again finds the restored EDID, not the placeholder, so nothing loops.
    assert(!nvrmRestoreDisplayEdid(panel, &current));

    // 2. Disconnected: nothing to restore.
    current = placeholder(kHandle);
    current.connected = false;
    assert(!nvrmRestoreDisplayEdid(panel, &current) && !current.overrideEdid);

    // 3. A different handle is a different display.
    current = placeholder(kHandle + 1);
    assert(!nvrmRestoreDisplayEdid(panel, &current));

    // 4. A real monitor swapped in during the sleep reports its own EDID, not the placeholder: left alone.
    current = placeholder(kHandle);
    current.edid.buffer[8] = 0x21; current.edid.buffer[9] = 0x63;
    finish_block(current.edid.buffer);
    assert(!nvrmRestoreDisplayEdid(panel, &current));

    // 5. A saved record that does not validate (checksum, block count, header) is never written back.
    current = placeholder(kHandle);
    nvrm_dpy_rec bad = panel;
    bad.edid[255] ^= 1;
    assert(!nvrmRestoreDisplayEdid(bad, &current));
    bad = panel;
    bad.edid[126] = 2;                     // says 3 blocks, only 2 present
    assert(!nvrmRestoreDisplayEdid(bad, &current));
    bad = panel;
    bad.edid[0] = 0x01;
    assert(!nvrmRestoreDisplayEdid(bad, &current));
    bad = panel;
    bad.edidSize = 0;
    assert(!nvrmRestoreDisplayEdid(bad, &current));

    // 6. A saved record that is itself the placeholder is not a real EDID.
    current = placeholder(kHandle);
    nvrm_dpy_rec fallback = makePanel(kHandle);
    fallback.edidSize = 128;
    fallback.edid[8] = 0x3a; fallback.edid[9] = 0xc4; fallback.edid[10] = 0; fallback.edid[11] = 0;
    fallback.edid[126] = 0;
    finish_block(fallback.edid);
    assert(!nvrmRestoreDisplayEdid(fallback, &current));

    puts("PASS: S3 EDID fallback");
    return 0;
}
'''

test = fixture.replace("// EDID_VALID", validator).replace("// EDID_RESTORE_PLACEHOLDER", edid_logic)
with tempfile.TemporaryDirectory(prefix="nm-s3-edid-") as directory:
    path = Path(directory)
    (path / "test.cpp").write_text(test)
    subprocess.run(["clang++", "-std=c++17", str(path / "test.cpp"), "-o", str(path / "test")], check=True)
    subprocess.run([str(path / "test")], check=True)
