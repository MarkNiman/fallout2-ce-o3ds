#pragma once

#include <stdbool.h>
#include <stdint.h>

// Wire v2. Fields are grouped into named columns in the on-card JSON.
enum {
    SUITE_MAGIC = 0x4f334232, SUITE_SKIP = 0x534b4950, SUITE_DONE = 0x444f4e45,
    SUITE_LIMIT = 240, SUITE_REFERENCES = 6, SUITE_STATS = 16
};

typedef struct {
    uint32_t packets, size, batch, threaded, requested_bytes, pps;
    uint32_t stats[SUITE_STATS];
    bool skipped;
} SuiteTrial;

void bench_trial(const SuiteTrial *trial);
void bench_suite(void);
