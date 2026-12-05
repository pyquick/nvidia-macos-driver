/* nvmtl_mip_fill.h - how the levels above 0 of a mipmapped texture get filled.
 *
 * CoreAnimation uploads only level 0 of the mipmapped texture it draws an icon into and samples it trilinear when
 * the layer is smaller than the image, so the levels nobody wrote have to be filled by the driver. The 8-bit integer
 * formats have a CPU box filter; every other format the device can blit goes to the GPU chain
 * (nvmtl_vk_cmd_image_gen_mipmaps), the same one generateMipmapsForTexture: uses.
 *
 * The decision lives here so tools/test_mip_fill.c can hold it to its table without a GPU.
 */
#ifndef NVMTL_MIP_FILL_H
#define NVMTL_MIP_FILL_H
#include <stdint.h>

#define NVMTL_MIP_NONE 0   /* leave the levels as they are, as before */
#define NVMTL_MIP_CPU  1   /* *cpu_bpp is set to the texel size the CPU box filter moves */
#define NVMTL_MIP_GPU  2   /* the device's blit chain fills the levels */

/* The MTLPixelFormat numbers this table is written in. NVMTLObjects.m checks them against Metal's own enum at build
 * time, so a value that moves stops the build instead of mis-filling a texture. */
#define NVMTL_MPF_A8UNORM             1u
#define NVMTL_MPF_R8UNORM            10u
#define NVMTL_MPF_R8UNORM_SRGB       11u
#define NVMTL_MPF_RG8UNORM           30u
#define NVMTL_MPF_RG8UNORM_SRGB      31u
#define NVMTL_MPF_RGBA8UNORM         70u
#define NVMTL_MPF_RGBA8UNORM_SRGB    71u
#define NVMTL_MPF_BGRA8UNORM         80u
#define NVMTL_MPF_BGRA8UNORM_SRGB    81u
#define NVMTL_MPF_RGBA16FLOAT       115u
/* the depth/stencil formats (250 Depth16Unorm .. 262 X24_Stencil8): a blit of one is not a colour copy, and the
 * generator blits as colour. Apple's extended-range colour formats sit at 552+, above this range. */
#define NVMTL_MPF_DEPTH_STENCIL_LO 250u
#define NVMTL_MPF_DEPTH_STENCIL_HI 262u
/* the 4:2:2 video format: decoded on use, never sampled through its own texels */
#define NVMTL_MPF_BGRG422           241u

/* path for a 2D, uncompressed, single-layer, non-sparse image whose whole level 0 was just uploaded.
 * mtl_type is Metal's texture type (2 = 2D), bw > 1 marks a block-compressed format, w/h are the level 0 size. */
static inline int nvmtl_mip_fill_path(uint32_t pf, uint32_t mtl_type, uint32_t bw,
                                      uint32_t layers, uint32_t w, uint32_t h,
                                      int sparse, uint32_t *cpu_bpp)
{
    if (cpu_bpp) *cpu_bpp = 0;
    if (mtl_type != 2 || bw > 1 || layers > 1 || !w || !h || w > 2048 || h > 2048 || sparse) return NVMTL_MIP_NONE;
    uint32_t bpp;
    switch (pf) {
        case NVMTL_MPF_A8UNORM: case NVMTL_MPF_R8UNORM: case NVMTL_MPF_R8UNORM_SRGB: bpp = 1; break;
        case NVMTL_MPF_RG8UNORM: case NVMTL_MPF_RG8UNORM_SRGB: bpp = 2; break;
        case NVMTL_MPF_RGBA8UNORM: case NVMTL_MPF_RGBA8UNORM_SRGB:
        case NVMTL_MPF_BGRA8UNORM: case NVMTL_MPF_BGRA8UNORM_SRGB: bpp = 4; break;
        default: bpp = 0; break;
    }
    if (bpp) { if (cpu_bpp) *cpu_bpp = bpp; return NVMTL_MIP_CPU; }
    if (pf == NVMTL_MPF_BGRG422) return NVMTL_MIP_NONE;
    if (pf >= NVMTL_MPF_DEPTH_STENCIL_LO && pf <= NVMTL_MPF_DEPTH_STENCIL_HI) return NVMTL_MIP_NONE;   /* not a colour blit */
    return NVMTL_MIP_GPU;
}
#endif
