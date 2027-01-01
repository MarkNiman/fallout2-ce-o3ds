#include "workloads.h"
#include "bench.h"

#include <errno.h>
#include <fcntl.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

enum {
    MIB = 1024 * 1024,
    CPU_BATCH = 32768,
    SD_BLOCK = 64 * 1024,
    SD_BYTES = 4 * MIB
};

// Volatile accesses only at batch boundaries. A single chain measures
// dependent iterations, not peak instruction throughput or CPU frequency.
static volatile uint32_t int_state;
static volatile float float_state;

static uint32_t xorshift32(uint32_t x)
{
    x ^= x << 13;
    x ^= x >> 17;
    return x ^ (x << 5);
}

static void integer_batch(void *unused)
{
    (void)unused;
    uint32_t x = int_state;
    for (unsigned i = 0; i < CPU_BATCH; ++i)
        x = xorshift32(x);
    int_state = x;
}

static void float_batch(void *unused)
{
    (void)unused;
    float x = float_state;
    for (unsigned i = 0; i < CPU_BATCH; ++i)
        x = (3.9f * x) * (1.0f - x);
    float_state = x;
}

typedef struct {
    uint8_t *src, *dst;
    size_t size;
} Copy;

// Force each repeated copy through the actual memcpy implementation.
static void *(*volatile copy_bytes)(void *, const void *, size_t) = memcpy;

static void copy_batch(void *context)
{
    const Copy *copy = context;
    for (size_t i = 0; i < MIB; i += copy->size)
        copy_bytes(copy->dst, copy->src, copy->size);
}

// Measure only the work, excluding power and input checks. Stop promptly on
// an invalid clock instead of spinning forever or reporting an infinite rate.
static double batches_per_second(void (*batch)(void *), void *context)
{
    if (bench_cancelled())
        return 0;
    batch(context);
    double elapsed = 0;
    unsigned count = 0;
    while (elapsed < 0.5) {
        if (bench_cancelled())
            return 0;
        double start = bench_now();
        batch(context);
        double seconds = bench_now() - start;
        if (!(seconds > 0)) {
            bench_error("clock", "No elapsed time");
            return 0;
        }
        elapsed += seconds;
        ++count;
    }
    return count / elapsed;
}

void bench_cpu(void)
{
    int_state = 0x92f95c1bu;
    float_state = 0.375f;
    bench_status("CPU: integer");
    double rate = batches_per_second(integer_batch, NULL);
    if (rate <= 0)
        return;
    bench_metric("cpu.int32", rate * CPU_BATCH / 1e6, "Miter/s");

    bench_status("CPU: float");
    rate = batches_per_second(float_batch, NULL);
    if (rate > 0)
        bench_metric("cpu.float32", rate * CPU_BATCH / 1e6, "Miter/s");
}

void bench_memory(void)
{
    if (bench_cancelled())
        return;
    uint8_t *buffers = malloc(2 * MIB);
    if (!buffers) {
        bench_error("mem", "Need 2 MiB of free memory");
        return;
    }
    const size_t sizes[] = {4096, MIB};
    Copy copy = {buffers, buffers + MIB, 0};
    memset(copy.src, 0x5a, MIB);
    memset(copy.dst, 0, MIB);
    for (size_t i = 0; i < sizeof(sizes) / sizeof(sizes[0]); ++i) {
        copy.size = sizes[i];
        bench_status(copy.size == MIB ? "Copy: 1 MiB" : "Copy: 4 KiB");
        double rate = batches_per_second(copy_batch, &copy);
        if (rate <= 0)
            break;
        if (memcmp(copy.src, copy.dst, copy.size) != 0) {
            bench_error("mem", "Copy verification failed");
            break;
        }
        bench_metric(copy.size == MIB ? "mem.copy1m" : "mem.copy4k", rate, "MiB/s");
    }
    free(buffers);
}

static int create_scratch(const char *dir, char *path, size_t capacity)
{
    if (!dir || !*dir)
        return -1;
    for (unsigned i = 0; i < 32; ++i) {
        int n = snprintf(path, capacity, "%s/btest%02u.tmp", dir, i);
        if (n < 0 || (size_t)n >= capacity)
            break;
        int fd = open(path, O_CREAT | O_EXCL | O_RDWR, 0600);
        if (fd >= 0 || errno != EEXIST)
            return fd;
    }
    return -1;
}

void bench_storage(const char *output_dir)
{
    if (bench_cancelled())
        return;
    uint8_t *pattern = malloc(2 * SD_BLOCK);
    if (!pattern) {
        bench_error("sd", "Need 128 KiB of free memory");
        return;
    }
    uint8_t *actual = pattern + SD_BLOCK;
    uint32_t seed = 0x45faaa12u;
    for (size_t i = 0; i < SD_BLOCK; ++i) {
        seed = xorshift32(seed);
        pattern[i] = (uint8_t)seed;
    }

    char path[256];
    int fd = create_scratch(output_dir, path, sizeof(path));
    if (fd < 0) {
        bench_error("sd", "Cannot create test file");
        free(pattern);
        return;
    }

    double seconds[2] = {0, 0};
    bool verified = false;
    for (int pass = 0; pass < 2; ++pass) {
        bench_status(pass ? "SD: read and verify" : "SD: write 4 MiB");
        for (uint32_t i = 0; i < SD_BYTES / SD_BLOCK; ++i) {
            if (bench_cancelled())
                goto cleanup;
            // Detect duplicated or reordered blocks as well as damaged bytes.
            memcpy(pattern, &i, sizeof(i));
            double start = bench_now();
            ssize_t n = pass ? read(fd, actual, SD_BLOCK) : write(fd, pattern, SD_BLOCK);
            seconds[pass] += bench_now() - start;
            if (n != SD_BLOCK) {
                bench_error("sd", pass ? "Read failed or short" : "Write failed or short");
                goto cleanup;
            }
            if (pass && memcmp(pattern, actual, SD_BLOCK) != 0) {
                bench_error("sd", "Readback mismatch");
                goto cleanup;
            }
        }
        if (!pass) {
            double start = bench_now();
            int rc = fsync(fd);
            seconds[pass] += bench_now() - start;
            if (rc != 0 || lseek(fd, 0, SEEK_SET) != 0) {
                bench_error("sd", "Flush or seek failed");
                goto cleanup;
            }
        }
    }
    verified = true;

cleanup:
    free(pattern);
    if (close(fd) != 0) {
        bench_error("sd", "Close failed");
        verified = false;
    }
    if (unlink(path) != 0) {
        bench_error("sd", "Cannot remove test file");
        return;
    }
    if (verified) {
        if (!(seconds[0] > 0 && seconds[1] > 0)) {
            bench_error("clock", "No elapsed time");
            return;
        }
        bench_metric("sd.write", (SD_BYTES / MIB) / seconds[0], "MiB/s");
        bench_metric("sd.read", (SD_BYTES / MIB) / seconds[1], "MiB/s");
    }
}
