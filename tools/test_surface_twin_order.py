#!/usr/bin/env python3
"""Published twins: a reader samples only a complete copy, a writer never overwrites a slot being read.

WindowServer samples an application's window layers while the application's GPU work is still in flight. It waited
10 ms for the writer's busy tag, gave up, and composited the half-written surface; the window flickered. The fix has
the writer copy each completed frame into one of NVMTL_TWIN_SLOTS global IOSurfaces, tagged complete only when the
whole command buffer has executed, and has the reader sample a complete copy it claims for the life of its own
command buffer.

The protocol functions are cut out of the sources (plugin/NVMTLDevice.m, plugin/NVMTLObjects.m) and compiled here,
so a change to the rules is what the test runs. Report: with the protocol a reader never sees two halves of
different frames, and the writer never picks a slot a reader holds; the control arm reads a live buffer being
written and does tear, so the detection is real.

usage: test_surface_twin_order.py [repo root]"""
import pathlib, re, subprocess, sys, tempfile

root = pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else pathlib.Path(__file__).resolve().parents[1])
fails = 0


def check(name, ok, detail=''):
    global fails
    print(('ok   ' if ok else 'FAIL ') + name + (f' ({detail})' if detail else ''))
    fails += not ok


def block(text, start, end):
    a = text.find(start)
    if a < 0:
        return None
    a = text.find('\n', a)
    b = text.find(end, a)
    if b < 0:
        return None
    return text[a + 1:b]


device = (root / 'plugin/NVMTLDevice.m').read_text()
objs = (root / 'plugin/NVMTLObjects.m').read_text()
event = (root / 'plugin/NVMTLEventSync.m').read_text()
hdr = (root / 'plugin/NVMTLObjects.h').read_text()

busy = block(device, '// TWIN-BUSY-BEGIN', '// TWIN-BUSY-END')
proto = block(objs, '// TWIN-PROTOCOL-BEGIN', '// TWIN-PROTOCOL-END')
slots = re.search(r'#define\s+NVMTL_TWIN_SLOTS\s+(\d+)', hdr)
check('the busy tag is a marked block of the plugin', busy is not None)
check('the twin protocol is a marked block of the plugin', proto is not None)
check('the slot count is defined in the header', slots is not None)

if fails:
    sys.exit(1)

check('four slots', slots.group(1) == '4', slots.group(0))
check('WindowServer never publishes (it is the reader)',
      'strcmp(me, "WindowServer")' in objs and 'nvmtl_twin_writer_ok' in objs)
check('a copy completes only when its whole command buffer has executed',
      'nvmtl_twin_done(' in event and '_twinPubs' in event and
      re.search(r'if \(!error && _twinPubs\.count\)', event) is not None)
i_done = event.find('nvmtl_twin_done((NVMTLTexture *)pub[0]')
i_live = event.find('nvmtl_busy_mark_done(self);')
check('twin completion is published before the live surface is marked done', 0 <= i_done < i_live)
check('a reader asks for twins and refuses to mix live and copied frames in one command buffer',
      'NVMTLSurfaceTwinWant' in objs and '_twinCbMode' in objs)
check('the writer copies only under a reader lease, not for every drawable',
      re.search(r'if \(!nvmtl_twin_wanted\(r->_surf\)\) return 0;', objs) is not None and
      'nvmtl_twin_request' not in event)

harness = r'''
#include <pthread.h>
#include <stdatomic.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>
#include <IOSurface/IOSurface.h>
#include <CoreFoundation/CoreFoundation.h>

typedef unsigned long NSUInteger;   // the plugin's C blocks spell it as Foundation does

@@SLOTS@@

@@BUSY@@

@@PROTOCOL@@

#define FRAMES 600

static IOSurfaceRef make_twin(void)
{
    int32_t w = 1, h = 1, bpp = 4, fmt = 0x42475241, one = 1;
    CFNumberRef nw = CFNumberCreate(NULL, kCFNumberSInt32Type, &w);
    CFNumberRef nh = CFNumberCreate(NULL, kCFNumberSInt32Type, &h);
    CFNumberRef nb = CFNumberCreate(NULL, kCFNumberSInt32Type, &bpp);
    CFNumberRef nf = CFNumberCreate(NULL, kCFNumberSInt32Type, &fmt);
    CFNumberRef ng = CFNumberCreate(NULL, kCFNumberSInt32Type, &one);
    const void *keys[] = { kIOSurfaceWidth, kIOSurfaceHeight, kIOSurfaceBytesPerElement, kIOSurfacePixelFormat, kIOSurfaceIsGlobal };
    const void *vals[] = { nw, nh, nb, nf, ng };
    CFDictionaryRef d = CFDictionaryCreate(NULL, keys, vals, 5, &kCFTypeDictionaryKeyCallBacks, &kCFTypeDictionaryValueCallBacks);
    IOSurfaceRef s = IOSurfaceCreate(d);
    CFRelease(d); CFRelease(nw); CFRelease(nh); CFRelease(nb); CFRelease(nf); CFRelease(ng);
    return s;
}

static IOSurfaceRef twin[NVMTL_TWIN_SLOTS];
static _Atomic uint32_t halves[NVMTL_TWIN_SLOTS][2];   // what a copy carries: two halves of one frame
static _Atomic int writer_done;
static long reads, torn, mismatched;

static void *writer_thread(void *arg)
{
    (void)arg;
    unsigned next = 0;
    unsigned long long f = 1;
    while (f <= FRAMES) {
        unsigned claimed = 0;
        for (int i = 0; i < NVMTL_TWIN_SLOTS; i++) if (nvmtl_twin_claimed(twin[i])) claimed |= 1u << i;
        const int pick = nvmtl_twin_pick(next, claimed);
        if (pick < 0) { usleep(100); continue; }             // every slot is in a reader's hands
        const uint64_t seq = f;
        nvmtl_busy_write(twin[pick], 0, seq, 0);
        if (nvmtl_twin_claimed(twin[pick])) continue;        // claimed meanwhile: not copied, stays in flight
        atomic_store_explicit(&halves[pick][0], (uint32_t)seq, memory_order_relaxed);
        usleep(150);
        atomic_store_explicit(&halves[pick][1], (uint32_t)seq, memory_order_relaxed);
        nvmtl_busy_write(twin[pick], 0, seq, 1);
        next = (next + 1) % NVMTL_TWIN_SLOTS;
        f++;
        usleep(100);
    }
    atomic_store(&writer_done, 1);
    return NULL;
}

static void *reader_thread(void *arg)
{
    (void)arg;
    unsigned long long token = 0;
    while (!atomic_load(&writer_done) || reads < 200) {
        unsigned done_mask = 0;
        uint64_t seq[NVMTL_TWIN_SLOTS] = {0};
        for (int i = 0; i < NVMTL_TWIN_SLOTS; i++) {
            nvmtl_busy_tag t;
            if (nvmtl_busy_read(twin[i], 0, &t) && t.done) { done_mask |= 1u << i; seq[i] = t.seq; }
        }
        const int best = nvmtl_twin_best(seq, done_mask);
        if (best < 0) { usleep(50); continue; }
        nvmtl_twin_claim c = { (int32_t)getpid(), 0, clock_gettime_nsec_np(CLOCK_MONOTONIC_RAW), ++token };
        nvmtl_twin_claim_write(twin[best], &c);
        nvmtl_busy_tag tt;
        if (!nvmtl_busy_read(twin[best], 0, &tt) || !tt.done || tt.seq != seq[best]) {
            nvmtl_twin_claim z = {0}; nvmtl_twin_claim_write(twin[best], &z); continue;
        }
        const uint32_t a = atomic_load_explicit(&halves[best][0], memory_order_relaxed);
        usleep(80);
        const uint32_t b = atomic_load_explicit(&halves[best][1], memory_order_relaxed);
        reads++;
        if (a != b) torn++;
        else if ((uint64_t)a != seq[best]) mismatched++;
        usleep(60);                                          // the claim lives for the reader's command buffer
        nvmtl_twin_claim z = {0}; nvmtl_twin_claim_write(twin[best], &z);
    }
    return NULL;
}

static _Atomic uint32_t live[2];
static volatile int live_stop;

static void *live_writer(void *arg)
{
    (void)arg;
    uint32_t f = 1;
    while (!live_stop) {
        atomic_store_explicit(&live[0], f, memory_order_relaxed);
        usleep(300);
        atomic_store_explicit(&live[1], f, memory_order_relaxed);
        f++;
        usleep(300);
    }
    return NULL;
}

static int naive_tears(void)
{
    pthread_t th;
    live_stop = 0;
    pthread_create(&th, NULL, live_writer, NULL);
    int tears = 0;
    for (int i = 0; i < 4000; i++) {
        const uint32_t a = atomic_load_explicit(&live[0], memory_order_relaxed);
        usleep(80);
        const uint32_t b = atomic_load_explicit(&live[1], memory_order_relaxed);
        if (a != b) tears++;
    }
    live_stop = 1;
    pthread_join(th, NULL);
    return tears;
}

int main(void)
{
    int unit_ok = 1;
    // The writer never picks a slot a reader holds, and never wraps into a held slot.
    unit_ok &= nvmtl_twin_pick(0, 0) == 0;
    unit_ok &= nvmtl_twin_pick(0, 1u << 1) == 0;
    unit_ok &= nvmtl_twin_pick(1, 1u << 1) == 2;
    unit_ok &= nvmtl_twin_pick(3, 0xFu) == -1;
    // The reader takes the newest complete slot, never one still in flight.
    {
        const uint64_t s[NVMTL_TWIN_SLOTS] = { 7, 9, 5, 8 };
        unit_ok &= nvmtl_twin_best(s, 0x0u) == -1;
        unit_ok &= nvmtl_twin_best(s, 0x5u) == 0;   // slots 0 and 2 complete: 7 beats 5
        unit_ok &= nvmtl_twin_best(s, 0xAu) == 1;   // slots 1 and 3 complete: 9 beats 8
    }
    printf("unit %d\n", unit_ok);

    // Copies are made only while a reader has sampled the surface within the lease.
    int lease_ok = 1;
    lease_ok &= !nvmtl_twin_lease_live(0, 1000000);
    lease_ok &= nvmtl_twin_lease_live(1000, 1000);
    lease_ok &= nvmtl_twin_lease_live(1000, 1000 + NVMTL_TWIN_WANT_LEASE_NS);
    lease_ok &= !nvmtl_twin_lease_live(1000, 1000 + NVMTL_TWIN_WANT_LEASE_NS + 1);
    lease_ok &= nvmtl_twin_lease_live(2000, 1000);   // a stamp slightly ahead of this clock is live
    {
        IOSurfaceRef s = make_twin();
        if (!s) { printf("lease surface failed\n"); return 1; }
        lease_ok &= !nvmtl_twin_wanted(s);           // nothing asked for it yet
        nvmtl_twin_request(s);                       // a reader sampled it
        lease_ok &= nvmtl_twin_wanted(s);
        const uint64_t old = clock_gettime_nsec_np(CLOCK_MONOTONIC_RAW) - 2 * NVMTL_TWIN_WANT_LEASE_NS;
        CFDataRef d = CFDataCreate(NULL, (const UInt8 *)&old, sizeof old);
        IOSurfaceSetValue(s, CFSTR("NVMTLSurfaceTwinWant"), d); CFRelease(d);
        lease_ok &= !nvmtl_twin_wanted(s);           // the reader stopped: no more copies
        CFRelease(s);
    }
    printf("lease %d\n", lease_ok);

    for (int i = 0; i < NVMTL_TWIN_SLOTS; i++) {
        twin[i] = make_twin();
        if (!twin[i]) { printf("surface %d failed\n", i); return 1; }
    }
    pthread_t w, r;
    pthread_create(&w, NULL, writer_thread, NULL);
    pthread_create(&r, NULL, reader_thread, NULL);
    pthread_join(w, NULL);
    pthread_join(r, NULL);
    printf("twin reads=%ld torn=%ld mismatched=%ld\n", reads, torn, mismatched);
    printf("naive tears=%d\n", naive_tears());
    return 0;
}
'''
harness = (harness.replace('@@SLOTS@@', slots.group(0))
                  .replace('@@BUSY@@', busy)
                  .replace('@@PROTOCOL@@', proto))

with tempfile.TemporaryDirectory() as d:
    d = pathlib.Path(d)
    (d / 't.c').write_text(harness)
    r = subprocess.run(['xcrun', 'clang', '-O1', '-pthread', '-Wno-deprecated-declarations',
                        '-o', str(d / 't'), str(d / 't.c'),
                        '-framework', 'IOSurface', '-framework', 'CoreFoundation'],
                       capture_output=True, text=True)
    check('the cut-out protocol compiles', r.returncode == 0, r.stderr[-400:])
    if r.returncode != 0:
        sys.exit(1)
    run = subprocess.run([str(d / 't')], capture_output=True, text=True, timeout=180)
    out = run.stdout
    print(out.strip())
    m = re.search(r'unit (\d+)', out)
    check('slot choice: a claimed slot is skipped, all claimed means no publish',
          m is not None and m.group(1) == '1')
    m = re.search(r'lease (\d+)', out)
    check('copies happen only under a live reader lease', m is not None and m.group(1) == '1')
    m = re.search(r'twin reads=(\d+) torn=(\d+) mismatched=(\d+)', out)
    ok = m is not None
    check('the twin arm sampled', ok and int(m.group(1)) >= 200, m.group(0) if m else 'no line')
    check('no reader saw two halves of different frames',
          ok and int(m.group(2)) == 0, m.group(0) if m else 'no line')
    check('no reader saw an older frame under a newer tag',
          ok and int(m.group(3)) == 0, m.group(0) if m else 'no line')
    n = re.search(r'naive tears=(\d+)', out)
    check('control: reading a live buffer being written does tear',
          n is not None and int(n.group(1)) > 0, n.group(0) if n else 'no line')

print('surface twin order: %s' % ('PASS' if not fails else f'{fails} FAILED'))
sys.exit(1 if fails else 0)
