#!/usr/bin/env python3
"""Exercise the eDP MUX state save/restore NVRM runs around system sleep (nvrms3fix=1).

The real code is lifted out of kexts/NVRM/NVRM.cpp and compiled against a fixture that models the GPU's ACPI node, the
MUX child and its MXDM/MXDS/DMMP/DLRP/LRST methods. Adapted from xnpty/S3-eDP-Wake-Fix (PolyForm Noncommercial 1.0.0,
commit de9a9244deb974b19242d812a4dd33af8b92932e); the checks below are the cases that patch pins.
"""
from pathlib import Path
import subprocess
import tempfile

root = Path(__file__).resolve().parents[1]
source = (root / "kexts/NVRM/NVRM.cpp").read_text()

state_start = source.index("struct S3PanelState")
state = source[state_start:source.index("#define NVRM_MAX_HEADS", state_start)]
impl_start = source.index("static IOReturn s3PanelMethod(")
logic = source[impl_start:source.index("// Linux order (nvidia_suspend)", impl_start)]

fixture = r'''
#include <cassert>
#include <cstdint>
#include <cstring>
#include <cstdio>

using UInt16 = uint16_t;
using UInt32 = uint32_t;
using UInt64 = uint64_t;
using IOReturn = int;
constexpr int kIOReturnSuccess = 0, kIOReturnNoMemory = -1;
int trueValue;
int *kOSBooleanTrue = &trueValue;

// what the fake ACPI tree currently says
bool deepIdle = false;
UInt32 bootS3Fix = 1, bootLoqS3 = 0;
bool refuseMux0x11 = false, refuseMuxAll = false;
bool acpiPresent = true, lcdPresent = true, hasDmmpDlrp = true, hasLrst = true;
UInt32 muxPad = 0x10002, resetPad = 0x10003, mode = 2, route = 2, reset = 2;
int muxWrites = 0, resetWrites = 0;

struct OSObject {
    UInt32 value = 0;
    const char *str = nullptr;
    virtual void release() { delete this; }
    virtual ~OSObject() = default;
};
struct OSString : OSObject {
    explicit OSString(const char *s) { str = s; }
    const char *getCStringNoCopy() const { return str; }
};
struct OSNumber {
    static OSObject *withNumber(UInt32 n, int) { auto *o = new OSObject(); o->value = n; return o; }
};
struct IORegistryPlane {};
static IORegistryPlane gAcpiPlaneInstance;

struct IORegistryEntry;
struct OSIterator {
    int idx = 0;
    IORegistryEntry *items[4] = {};
    int count = 0;
    IORegistryEntry *getNextObject();
    void release() { delete this; }
};

struct IORegistryEntry : OSObject {
    static IORegistryEntry *fromPath(const char *);
    static const IORegistryPlane *getPlane(const char *name) {
        return !strcmp(name, "IOACPIPlane") ? &gAcpiPlaneInstance : nullptr;
    }
    void retain() {}
    void release() override {}
};

struct IOACPIPlatformDevice : IORegistryEntry {
    bool isGpu = false;
    UInt64 adr = 0xffffffff8000a450ULL;
    OSIterator *getChildIterator(const IORegistryPlane *plane);
    int validateObject(const char *name) {
        if (!strcmp(name, "DMMP") || !strcmp(name, "DLRP")) return (isGpu && hasDmmpDlrp) ? 0 : -2;
        if (!strcmp(name, "LRST")) return (!isGpu && hasLrst) ? 0 : -2;
        if (!strcmp(name, "MXDM") || !strcmp(name, "MXDS")) return !isGpu ? 0 : -2;
        return -2;
    }
    int evaluateInteger(const char *name, UInt64 *out) {
        assert(!strcmp(name, "_ADR"));
        *out = adr;
        return 0;
    }
    int evaluateInteger(const char *name, UInt32 *out, OSObject **param = nullptr, int = 0) {
        if (!strcmp(name, "DMMP")) { if (!hasDmmpDlrp) return -2; *out = muxPad; }
        else if (!strcmp(name, "DLRP")) { if (!hasDmmpDlrp) return -2; *out = resetPad; }
        else if (!strcmp(name, "MXDM")) { assert(!(*param)->value); *out = mode; }
        else if (!strcmp(name, "LRST")) { if (!hasLrst) return -2; assert(!(*param)->value); *out = reset; }
        else if (!strcmp(name, "MXDS")) {
            UInt32 arg = (*param)->value;
            if (arg) {
                ++muxWrites;
                if (refuseMuxAll) return -2;
                if (arg == 0x11 && refuseMux0x11) return -2;
                route = 2;
                *out = 1;
            } else *out = route;
        } else return -2;
        return 0;
    }
    int evaluateObject(const char *name, void *, OSObject **param, int = 0) {
        assert(!strcmp(name, "LRST"));
        if (!hasLrst) return -2;
        assert((*param)->value == 1 || (*param)->value == 2);
        ++resetWrites;
        reset = (*param)->value;
        return 0;
    }
};

IORegistryEntry *OSIterator::getNextObject() { return idx < count ? items[idx++] : nullptr; }

IORegistryEntry *IORegistryEntry::fromPath(const char *path) {
    static IOACPIPlatformDevice gpu, lcd;
    gpu.isGpu = true;
    lcd.isGpu = false;
    if (!strcmp(path, "LCD0")) return lcdPresent ? &lcd : nullptr;
    if (strstr(path, "PEGP") || strstr(path, "PEG1")) return acpiPresent ? &gpu : nullptr;
    return nullptr;
}

OSIterator *IOACPIPlatformDevice::getChildIterator(const IORegistryPlane *plane) {
    if (!plane || !isGpu) return nullptr;
    auto *it = new OSIterator();
    if (lcdPresent) it->items[it->count++] = IORegistryEntry::fromPath("LCD0");
    return it;
}

#define OSDynamicCast(type, object) dynamic_cast<type *>(object)
#define OSSafeReleaseNULL(entry) do { if (entry) { entry->release(); entry = nullptr; } } while (0)
#define LOG(...) do {} while (0)

bool PE_parse_boot_argn(const char *key, UInt32 *value, unsigned) {
    if (!strcmp(key, "nvrms3fix")) { *value = bootS3Fix; return bootS3Fix != 0; }
    if (!strcmp(key, "nvrmloqs3")) { *value = bootLoqS3; return bootLoqS3 != 0; }
    return false;
}

struct PCIFixture {
    UInt16 vendor = 0x10de;
    UInt16 configRead16(int off) const { return off == 0 ? vendor : 0; }
    OSObject *copyProperty(const char *key) const {
        if (!strcmp(key, "acpi-path") && acpiPresent)
            return new OSString("IOACPIPlane:/_SB/PC00/PEG1@10000/PEGP@0");
        return nullptr;
    }
} pci;

struct RootFixture {
    int *getProperty(const char *) { return deepIdle ? kOSBooleanTrue : nullptr; }
} root;

// S3_PANEL_STATE

struct NVRM {
    S3PanelState fS3PanelState;
    PCIFixture *fPCI = &pci;
    RootFixture *getPMRootDomain() const { return &root; }
    bool nvrmS3FixEnabled() const;
    IOACPIPlatformDevice *findPanelMuxDevice(IOACPIPlatformDevice **outGpuAcpi);
    void saveS3PanelState();
    void restoreS3PanelState();
};

// S3_PANEL_IMPLEMENTATION

int main() {
    NVRM d;

    // 1. A board with DMMP + DLRP + LRST: the panel fell back to the integrated GPU and is put back, link reset included;
    //    a second restore has nothing left to do.
    d.saveS3PanelState();
    assert(d.fS3PanelState.muxDevice && d.fS3PanelState.hasMuxPad && d.fS3PanelState.hasResetMethod);
    route = reset = 1;
    d.restoreS3PanelState();
    assert(muxWrites == 1 && resetWrites == 1 && route == 2 && reset == 2);
    d.restoreS3PanelState();
    assert(muxWrites == 1 && resetWrites == 1);

    // 2. An OEM MUX without DMMP/DLRP/LRST whose 0x11 argument is refused: 0x12 is tried next and recovers.
    hasDmmpDlrp = false;
    hasLrst = false;
    refuseMux0x11 = true;
    mode = 2; route = 2;
    d.saveS3PanelState();
    assert(d.fS3PanelState.hasMuxPad == false && d.fS3PanelState.hasResetMethod == false);
    route = 1;
    d.restoreS3PanelState();
    assert(route == 2 && muxWrites == 3 && resetWrites == 1);
    refuseMux0x11 = false;

    // 3. No internal-panel ACPI node (desktop, dGPU-only laptop): the save keeps nothing and the restore is a no-op.
    lcdPresent = false;
    d.saveS3PanelState();
    assert(d.fS3PanelState.muxDevice == nullptr);
    d.restoreS3PanelState();
    assert(muxWrites == 3);
    lcdPresent = true;

    // 4. The legacy single-machine boot-arg still turns the feature on.
    bootS3Fix = 0; bootLoqS3 = 1;
    hasDmmpDlrp = true; hasLrst = true;
    route = 2; reset = 2;
    d.saveS3PanelState();
    assert(d.fS3PanelState.muxDevice != nullptr);
    d.restoreS3PanelState();
    bootS3Fix = 1; bootLoqS3 = 0;

    // 5. The MUX reports a different mode after wake (the firmware changed the setup): nothing is written.
    d.saveS3PanelState();
    route = reset = 1;
    mode = 4;
    d.restoreS3PanelState();
    assert(muxWrites == 3 && resetWrites == 1 && route == 1);
    mode = 2;

    // 6. Every candidate argument is refused: the route is left as the firmware left it.
    route = mode = reset = 2;
    d.saveS3PanelState();
    route = reset = 1;
    refuseMuxAll = true;
    d.restoreS3PanelState();
    assert(route == 1 && resetWrites == 1);
    refuseMuxAll = false;

    // 7. The MUX pad changed across the sleep (a different node answers now): abort before writing.
    route = reset = 2;
    d.saveS3PanelState();
    route = 1;
    ++muxPad;
    d.restoreS3PanelState();
    assert(route == 1);

    // 8. DLRP == DMMP means one shared GPIO: the link reset state is not trusted and LRST is not written.
    route = reset = 2;
    resetPad = muxPad;
    d.saveS3PanelState();
    assert(d.fS3PanelState.hasResetMethod == false);
    reset = 1;
    d.restoreS3PanelState();
    assert(reset == 1);
    resetPad = 0x10003;

    // 9. Off for deep-idle machines, non-NVIDIA vendors, and with both boot-args absent.
    deepIdle = true; d.saveS3PanelState(); assert(d.fS3PanelState.muxDevice == nullptr); deepIdle = false;
    pci.vendor = 0x8086; d.saveS3PanelState(); assert(d.fS3PanelState.muxDevice == nullptr); pci.vendor = 0x10de;
    bootS3Fix = 0; bootLoqS3 = 0; d.saveS3PanelState(); assert(d.fS3PanelState.muxDevice == nullptr);

    puts("PASS: S3 eDP MUX save/restore");
    return 0;
}
'''

test = fixture.replace("// S3_PANEL_STATE", state).replace("// S3_PANEL_IMPLEMENTATION", logic)
with tempfile.TemporaryDirectory(prefix="nm-s3-panel-") as directory:
    path = Path(directory)
    (path / "test.cpp").write_text(test)
    subprocess.run(["clang++", "-std=c++17", str(path / "test.cpp"), "-o", str(path / "test")], check=True)
    subprocess.run([str(path / "test")], check=True)
