#define _POSIX_C_SOURCE 200809L

#include "bench.h"
#include "workloads.h"

#include <assert.h>
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

static unsigned cancel_at, polls, errors, metrics;
static int corrupt, stalled_clock;
static const char *last_error;
static const char *expected[] = {
    "cpu.int32", "cpu.float32", "mem.copy4k", "mem.copy1m", "sd.write", "sd.read",
};

// Known durations let us check byte/iteration conversions without claiming
// the host compiler's timing as console performance.
double bench_now(void)
{
    static double tick;
    if (!stalled_clock)
        tick += 0.25;
    return tick;
}

bool bench_cancelled(void)
{
    return cancel_at && ++polls >= cancel_at;
}

void bench_error(const char *key, const char *message)
{
    assert(key && *key && message && *message);
    ++errors;
    last_error = message;
}

void bench_metric(const char *key, double value, const char *unit)
{
    const double rates[] = {0.131072, 0.131072, 4, 4, 4 / 16.25, 4 / 16.0};
    assert(metrics < sizeof(expected) / sizeof(expected[0]));
    assert(strcmp(key, expected[metrics]) == 0);
    assert(strcmp(unit, metrics < 2 ? "Miter/s" : "MiB/s") == 0);
    assert(fabs(value - rates[metrics]) < 1e-8);
    ++metrics;
}

void bench_status(const char *message)
{
    if (corrupt && strstr(message, "read")) {
        FILE *file = fopen("btest01.tmp", "r+b");
        assert(file && fputc(123, file) == 123);
        assert(fclose(file) == 0);
    }
}

void bench_poll_power(void) {}

int main(void)
{
    char temp_dir[] = "/tmp/o3ds-workloads-XXXXXX";
    assert(mkdtemp(temp_dir) && chdir(temp_dir) == 0);

    // A pre-existing file must survive success, interruption and corruption.
    FILE *sentinel = fopen("btest00.tmp", "wb");
    assert(sentinel && fputs("keep", sentinel) >= 0);
    assert(fclose(sentinel) == 0);

    bench_cpu();
    bench_memory();
    bench_storage(".");
    assert(metrics == 6 && errors == 0);
    assert(access("btest01.tmp", F_OK) != 0);

    cancel_at = 4;
    bench_storage(".");
    assert(metrics == 6 && errors == 0 && polls >= cancel_at);
    assert(access("btest01.tmp", F_OK) != 0);
    bench_cpu();
    bench_memory();
    assert(metrics == 6 && errors == 0);
    cancel_at = 0;

    corrupt = 1;
    bench_storage(".");
    assert(metrics == 6 && errors == 1 && strstr(last_error, "mismatch"));
    assert(access("btest01.tmp", F_OK) != 0);
    bench_storage("bad-dir");
    assert(metrics == 6 && errors == 2);

    stalled_clock = 1;
    bench_cpu();
    assert(metrics == 6 && errors == 3);

    sentinel = fopen("btest00.tmp", "rb");
    char content[16];
    assert(sentinel && fgets(content, sizeof(content), sentinel));
    assert(strcmp(content, "keep") == 0);
    assert(fclose(sentinel) == 0 && unlink("btest00.tmp") == 0);
    assert(chdir("/") == 0 && rmdir(temp_dir) == 0);
    puts("CPU, memory and storage workload tests passed");
    return 0;
}
