/* nvmtl_schedule_policy.h - how much of a command buffer's surface writes are published before it reports "scheduled".
   Modes: 3 two-plane surfaces written through private images, 2 every private image, 1 every surface write, 0 none.
   Pure, so tools/test_schedule_policy.c proves it on the host. */
#ifndef NVMTL_SCHEDULE_POLICY_H
#define NVMTL_SCHEDULE_POLICY_H
#include <string.h>

/* The Chromium family hands layers to another process from its scheduled callbacks, and that process has no queue
   dependency on ours, so these processes publish every surface write first. Chrome, Chromium and Edge say so in
   their process name; every Electron app (and the rest of the family) runs its compositor in a GPU process started
   with --type=gpu-process, which identifies it whatever the application is called. */
static inline int nvmtl_schedule_is_chromium_family(const char *process)
{
    if (!process) return 0;
    return strstr(process, "Google Chrome") || strstr(process, "Chromium") || strstr(process, "Microsoft Edge");
}
/* `argv` is the process's own command line (`_NSGetArgc`/`_NSGetArgv`). */
static inline int nvmtl_schedule_argv_is_chromium(int argc, const char *const *argv)
{
    if (!argv) return 0;
    for (int i = 1; i < argc && argv[i]; i++)
        if (!strncmp(argv[i], "--type=gpu-process", 18) && (argv[i][18] == 0 || argv[i][18] == '=')) return 1;
    return 0;
}
/* `setting` is NVMTL_SCHEDULE_AFTER_SURFACE_WRITES (may be NULL). Only a single digit 0..3 is an override; anything else
   is ignored rather than turned into a mode number that no code path knows. */
static inline int nvmtl_schedule_after_mode_for(const char *setting, const char *process, int argc, const char *const *argv)
{
    if (setting && setting[0] >= '0' && setting[0] <= '3' && !setting[1]) return setting[0] - '0';
    return (nvmtl_schedule_is_chromium_family(process) || nvmtl_schedule_argv_is_chromium(argc, argv)) ? 1 : 3;
}
static inline int nvmtl_schedule_after_mode(const char *setting, const char *process)
{
    return nvmtl_schedule_after_mode_for(setting, process, 0, NULL);
}
#endif
