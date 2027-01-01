// Estimate available application-core scheduling time, with an intrusive
// low-priority worker. Never enable the worker in the default network mode.
#include <3ds.h>
#include <stdatomic.h>
#include "bench.h"
#include "probe.h"

static Thread worker;
static LightEvent wake;
static atomic_bool quit, measuring;
static atomic_uint count;
static double start, baseline;
static unsigned first;

static void idle_counter(void *unused)
{
    (void)unused;
    unsigned n = 0;
    while (!atomic_load_explicit(&quit, memory_order_relaxed)) {
        // Spend no spare CPU time while waiting for the PC or between tests.
        LightEvent_Wait(&wake);
        while (atomic_load_explicit(&measuring, memory_order_relaxed) &&
               !atomic_load_explicit(&quit, memory_order_relaxed))
            atomic_store_explicit(&count, ++n, memory_order_relaxed);
    }
}

void probe_close(void)
{
    if (!worker) return;
    atomic_store(&quit, true);
    LightEvent_Signal(&wake);
    threadJoin(worker, UINT64_MAX);
    threadFree(worker);
    worker = NULL;
    baseline = 0;
}

void bench_probe_start(void)
{
    if (!worker) return;
    first = atomic_load(&count);
    start = bench_now();
    atomic_store(&measuring, true);
    LightEvent_Signal(&wake);
}

static double rate(void)
{
    double elapsed = bench_now() - start;
    unsigned delta = atomic_load(&count) - first;
    atomic_store(&measuring, false);
    return elapsed > 0 ? delta / elapsed : 0;
}

bool probe_calibrate(void)
{
    bench_status("Calibrating core 0 idle probe...");
    LightEvent_Init(&wake, RESET_ONESHOT);
    atomic_store(&measuring, false);
    atomic_store(&quit, false);
    atomic_store(&count, 0);
    worker = threadCreate(idle_counter, NULL, 8192, 0x3f, 0, false);
    if (!worker) {
        bench_error("probe", "Worker unavailable");
        return false;
    }
    svcSleepThread(50000000);
    bench_probe_start();
    svcSleepThread(750000000);
    baseline = rate();
    if (baseline <= 0) {
        bench_error("probe", "No idle calibration ticks");
        probe_close();
        return false;
    }
    bench_metric("probe.idle_rate", baseline, "iterations/s");
    return true;
}

void bench_probe_finish(const char *key)
{
    if (!worker) return;
    double idle = rate() / baseline;
    bench_metric(key, idle > 1 ? 0.0 : 100.0 * (1.0 - idle), "%");
}
