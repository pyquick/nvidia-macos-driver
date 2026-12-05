/*
 * NullMoth NVIDIA driver for macOS
 * Copyright (c) 2026 NullMoth Systems.
 * SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
 */

#pragma once

#include <IOKit/IOLib.h>
#include <IOKit/IOLocks.h>
// IOPCIDevice (with its setBusMasterEnable) is marked deprecated in favour of PCIDriverKit, which runs in user space and
// cannot replace a kernel extension's PCI access; that deprecation is ignored from here on in this kext's sources.
#pragma clang diagnostic ignored "-Wdeprecated-declarations"
#include <IOKit/pci/IOPCIDevice.h>
#include <libkern/libkern.h>

extern "C" {
enum UvmPmaGpuMemoryType_tag {};
#define NVRM 1
// NVIDIA's open-gpu-kernel-modules headers (third-party) carry their own integer-conversion warnings under the kernel
// compiler's defaults; the exception is scoped to these includes and our code below stays checked.
#pragma clang diagnostic push
#pragma clang diagnostic ignored "-Wsign-conversion"
#pragma clang diagnostic ignored "-Wimplicit-int-conversion"
#pragma clang diagnostic ignored "-Wshorten-64-to-32"
#pragma clang diagnostic ignored "-Wc99-designator"
#include "cpuopsys.h"
#include "nv.h"
#include "os-interface.h"
#include "nv-kernel-rmapi-ops.h"
#pragma clang diagnostic pop
}
#undef NVRM

class IOMapper;

// Darwin's nv_dma_device: the per-GPU IOMapper that AppleVTD publishes and the
// address window RM validates every IOVA against. nv.h only forward-declares
// the type; Linux uses its own layout, so this one is private to the port.
struct nv_dma_device {
    IOMapper    *mapper;          // retained by NVRM; NULL when VT-d/remap is off
    IOPCIDevice *pci;             // NVRM's provider; not retained
    NvU64        limit;           // highest IOVA RM may receive
    NvU32        bits;            // device DMA address width from RM
    bool         remap_enabled;   // mapper present and not disabled by boot arg
};

#define NV_XNU_STUB_HIT(name) do { static bool _hit = false; if (!_hit) { _hit = true; kprintf("NVRM-xnu: STUB %s\n", (name)); } } while (0)

struct nv_xnu_pci_slot {
    IOPCIDevice *pci;
    NvU32 domain; NvU8 bus, slot, function;
};
extern "C" {
void nv_xnu_register_pci(IOPCIDevice *pci, NvU32 domain, NvU8 bus, NvU8 slot, NvU8 function);
void nv_xnu_register_all_pci(void);
NvBool nvkms_xnu_backlight(NvBool set, NvU32 *percent);   // os-nvkms-xnu.cpp: laptop panel brightness
void *kern_os_malloc(size_t size);
void  kern_os_free(void *addr);
// System sleep gate (NVRM.cpp), the nv_system_pm_lock of nv.c: macOS does not freeze processes for sleep, so every
// call into RM made for a client waits here while the GPU is in standby. Returns whether the caller was counted.
int  nv_xnu_pm_enter(void);
void nv_xnu_pm_exit(int counted);
void nv_xnu_iommu_report(void);
}
struct NvXnuPmUse {
    int counted;
    explicit NvXnuPmUse(bool use = true) : counted(use ? nv_xnu_pm_enter() : 0) {}
    ~NvXnuPmUse() { nv_xnu_pm_exit(counted); }
};
