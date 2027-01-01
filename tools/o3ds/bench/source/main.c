#include <3ds.h>
#include <stdatomic.h>
#include <stdio.h>
#include <string.h>
#include <sys/stat.h>
#include "bench.h"
#include "graphics.h"
#include "network.h"
#include "probe.h"
#include "report.h"
#include "workloads.h"

#ifndef BENCH_BUILD
#define BENCH_BUILD "local"
#endif
#define OUTPUT_DIR "sdmc:/3ds/o3ds-bench"

enum Mode { AUTO_NET, LOCAL, CPU, MEMORY, STORAGE, GRAPHICS, NETWORK, PROBED, BATTERY, NUM_MODES };
static const char *const ids[] = {
    "suite", "local", "cpu", "memory", "storage", "graphics", "network", "network_probe", "battery"
};
static const char *const labels[] = {
    "Auto Wi-Fi suite", "Local suite (CPU/RAM/SD/GPU)", "ARM11 integer + float", "Memory copy",
    "SD write + verify (4 MiB)", "PICA200 mono + stereo", "Network TCP + UDP",
    "Network + CPU estimate", "Battery log (up to 10 min)"
};

static Report run;
static double started;
static bool exiting, ptm_ok;
static int model_id = -1;
static atomic_bool interrupted;

static void on_apt_event(APT_HookType event, void *unused)
{
    (void)unused;
    if (event == APTHOOK_ONSUSPEND || event == APTHOOK_ONSLEEP)
        atomic_store(&interrupted, true);
}

double bench_now(void)
{
    return (double)svcGetSystemTick() / SYSCLOCK_ARM11;
}

bool bench_cancelled(void)
{
    if (!run.cancelled) {
        if (!aptMainLoop()) exiting = true;
        hidScanInput();
        if (exiting || atomic_load(&interrupted) || (hidKeysHeld() & (KEY_B | KEY_START)))
            run.cancelled = true;
    }
    return run.cancelled;
}

void bench_poll_power(void)
{
    if (run.samples == sizeof run.power / sizeof *run.power) {
        run.truncated = true;
        return;
    }
    PowerSample *p = &run.power[run.samples++];
    *p = (PowerSample){bench_now() - started, -1, -1, -999, -1, -1};
    u8 v;
    if (ptm_ok) {
        if (R_SUCCEEDED(PTMU_GetBatteryLevel(&v))) p->level = v;
        if (R_SUCCEEDED(PTMU_GetBatteryChargeState(&v))) p->charging = v != 0;
    }
    // Same read-only MCU register block used by Rosalina. Release the session
    // immediately. On systems without access, leave affected fields null.
    if (R_SUCCEEDED(mcuHwcInit())) {
        u8 data[4];
        if (R_SUCCEEDED(MCUHWC_ReadRegister(0x0A, data, sizeof data))) {
            p->temperature = (s8)data[0];
            p->percent256 = data[1] * 256 + data[2];
            p->millivolts = 20 * data[3];
        }
        mcuHwcExit();
    }
}

static void present(void)
{
    gfxFlushBuffers();
    gfxScreenSwapBuffers(GFX_BOTTOM, false);
}

void bench_trial(const SuiteTrial *trial)
{
    if (run.trial_count < SUITE_LIMIT) run.trials[run.trial_count++] = *trial;
    else run.truncated = true;
}

void bench_status(const char *message)
{
    // Keep two slots free for end-of-run readings on long automatic runs.
    if (strcmp(run.mode, "suite") != 0 ||
        (run.samples < 126 && (!run.samples ||
         bench_now() - started - run.power[run.samples - 1].time_s >= 5)))
        bench_poll_power();
    printf("\x1b[2J\x1b[1;1HOld 3DS Lab  /  %s\n\n%s\n\n", run.mode, message);
    printf("B: cancel    Keep the lid open\n");
    present();
}

void bench_metric(const char *key, double value, const char *unit)
{
    add_metric(&run, key, value, unit);
}

void bench_error(const char *key, const char *message)
{
    add_issue(&run, key, message);
}

static void battery(void)
{
    // Sample every 5 seconds. Keep the main thread responsive between samples.
    for (int i = 0; i <= 120; ++i) {
        if (bench_cancelled()) return;
        if (i) bench_poll_power();
        PowerSample *p = &run.power[run.samples - 1];
        if (p->level < 0 && p->percent256 < 0) {
            bench_error("battery", "Battery services unavailable");
            return;
        }
        printf("\x1b[2J\x1b[1;1HBattery  /  %.0f of 600 s\n\n", p->time_s);
        if (p->percent256 >= 0)
            printf("%.1f%%   %d mV   PCB %d C\n", p->percent256 / 256.0,
                   p->millivolts, p->temperature);
        else printf("Battery level %d/5 (limited)\n", p->level);
        printf("\nA: finish and save   B: cancel\n");
        present();
        if (p->level == 0 || (p->percent256 >= 0 && p->percent256 <= 5 * 256)) break;
        double next = started + 5.0 * (i + 1);
        if (i == 120) break;
        while (bench_now() < next) {
            if (bench_cancelled()) return;
            if (hidKeysDown() & KEY_A) goto done;
            gspWaitForVBlank();
        }
    }
done:
    bench_poll_power();
    bench_metric("battery.elapsed", bench_now() - started, "s");
    const PowerSample *first = run.power, *last = &run.power[run.samples - 1];
    if (first->percent256 >= 0 && last->percent256 >= 0)
        bench_metric("battery.delta", (last->percent256 - first->percent256) / 256.0, "pp");
    if (first->millivolts >= 0 && last->millivolts >= 0)
        bench_metric("battery.delta_mv", last->millivolts - first->millivolts, "mV");
    int peak = -999;
    for (unsigned i = 0; i < run.samples; ++i)
        if (run.power[i].temperature > peak) peak = run.power[i].temperature;
    if (peak != -999) bench_metric("battery.peak_pcb", peak, "C");
}

static void results(const char *saved)
{
    unsigned page = 0;
    const unsigned pages = run.count ? (run.count + 11) / 12 : 1;
    bool repaint = true;
    while (!exiting && aptMainLoop()) {
        if (repaint) {
            printf("\x1b[2J\x1b[1;1H%s  %s  %u/%u\n\n", run.mode,
                   report_status(&run), page + 1, pages);
            for (unsigned i = 12 * page; i < run.count && i < 12 * (page + 1); ++i) {
                const Metric *m = &run.metrics[i];
                printf("%-19.19s %9.4g %.8s\n", m->key, m->value, m->unit);
            }
            if (run.issues) printf("\n%.76s\n", run.errors[0]);
            if (saved) printf("\nSaved to /3ds/o3ds-bench/\n%s\n", saved);
            else printf("\nSave FAILED: check SD space/access\n");
            printf("\nLeft/right: page   A/B: menu\n");
            present();
            repaint = false;
        }
        gspWaitForVBlank();
        hidScanInput();
        u32 keys = hidKeysDown();
        if (keys & KEY_START) { exiting = true; break; }
        if (keys & (KEY_A | KEY_B)) break;
        if (keys & (KEY_LEFT | KEY_RIGHT)) {
            page = (page + ((keys & KEY_RIGHT) ? 1 : pages - 1)) % pages;
            repaint = true;
        }
    }
}

static void execute(enum Mode mode)
{
    memset(&run, 0, sizeof run);
    atomic_store(&interrupted, false);
    run.mode = ids[mode];
    run.build = BENCH_BUILD;
    run.model = model_id;
    started = bench_now();
    bench_poll_power();

    if (mode == LOCAL || mode == CPU) bench_cpu();
    if ((mode == LOCAL || mode == MEMORY) && !run.cancelled) {
        bench_metric("mem.app_region", osGetMemRegionSize(MEMREGION_APPLICATION) / 1048576.0, "MiB");
        bench_metric("mem.linear_free", linearSpaceFree() / 1048576.0, "MiB");
        bench_memory();
    }
    if ((mode == LOCAL || mode == STORAGE) && !run.cancelled) bench_storage(OUTPUT_DIR);
    if ((mode == LOCAL || mode == GRAPHICS) && !run.cancelled) bench_graphics();
    if (mode == AUTO_NET) bench_suite();
    if (mode == NETWORK || mode == PROBED) {
        if (mode == NETWORK || probe_calibrate()) bench_network();
        probe_close();
    }
    if (mode == BATTERY) battery();
    else bench_poll_power();
    if (atomic_load(&interrupted)) {
        run.cancelled = true;
        bench_error("system", "Sleep or HOME interrupted test");
    }
    run.duration = bench_now() - started;
    char path[128];
    bool saved = save_report(&run, OUTPUT_DIR, osGetTime(), path, sizeof path);
    if (!exiting) results(saved ? strrchr(path, '/') + 1 : NULL);
}

int main(void)
{
    gfxInitDefault();
    consoleInit(GFX_BOTTOM, NULL);
    aptHookCookie hook;
    aptHook(&hook, on_apt_event, NULL);
    mkdir("sdmc:/3ds", 0777);
    mkdir(OUTPUT_DIR, 0777);
    ptm_ok = R_SUCCEEDED(ptmuInit());
    if (R_SUCCEEDED(cfguInit())) {
        u8 model;
        if (R_SUCCEEDED(CFGU_GetSystemModel(&model))) model_id = model;
        cfguExit();
    }
    int selected = AUTO_NET;
    bool repaint = true;
    while (!exiting && aptMainLoop()) {
        if (repaint) {
            printf("\x1b[2J\x1b[1;1HOLD 3DS LAB v0.2  /  %.12s\n\n", BENCH_BUILD);
            for (int i = 0; i < NUM_MODES; ++i)
                printf("%c %s\n", selected == i ? '>' : ' ', labels[i]);
            printf("\nUp/down: select     A: start\nB: cancel test      START: exit\n\n");
            if (selected == AUTO_NET) {
                printf("One start for the entire series.\nTrusted LAN only. After A, on PC:\n");
                printf("py -3 suite.py <console-IP>\n");
                printf("Add --quick for a short check.\n");
            } else if (selected == NETWORK || selected == PROBED) {
                printf("Trusted LAN only. After A, on PC:\npy -3 network.py <console-IP>\n");
                if (selected == PROBED) printf("Probe uses spare core 0 cycles.\n");
            } else if (selected == GRAPHICS || selected == LOCAL) {
                printf("For visible 3D, raise the slider.\nKeep the lid open during tests.\n");
            } else if (selected == BATTERY) printf("5 s samples. A to finish early.\n");
            printf("\nLogs: /3ds/o3ds-bench/\n");
            present();
            repaint = false;
        }
        gspWaitForVBlank();
        hidScanInput();
        u32 keys = hidKeysDown();
        if (keys & KEY_START) break;
        if (keys & (KEY_UP | KEY_DOWN)) {
            selected = (selected + ((keys & KEY_DOWN) ? 1 : NUM_MODES - 1)) % NUM_MODES;
            repaint = true;
        } else if (keys & KEY_A) {
            execute((enum Mode)selected);
            repaint = true;
        }
    }
    aptUnhook(&hook);
    if (ptm_ok) ptmuExit();
    gfxExit();
    return 0;
}
