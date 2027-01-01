// Host adapter for the same O3B2 control session and C receiver as the 3DS.
#include "bench.h"
#include "report.h"
#include "suite.h"
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <time.h>

static Report run = { .model = -1, .mode = "suite", .build = BENCH_BUILD };
static double start;
static unsigned cancel_after;

double bench_now(void)
{
    struct timespec t;
    clock_gettime(CLOCK_MONOTONIC, &t);
    return t.tv_sec + 1e-9 * t.tv_nsec;
}

bool bench_cancelled(void)
{
    if (cancel_after && run.trial_count >= cancel_after) run.cancelled = true;
    return run.cancelled;
}

void bench_status(const char *msg)
{
    if (!start) {
        start = bench_now();
        puts(msg);
        fflush(stdout);
    }
}

void bench_trial(const SuiteTrial *trial)
{
    if (run.trial_count >= SUITE_LIMIT) abort();
    run.trials[run.trial_count++] = *trial;
}

void bench_metric(const char *key, double value, const char *unit)
{
    add_metric(&run, key, value, unit);
}

void bench_error(const char *key, const char *msg)
{
    add_issue(&run, key, msg);
}

int main(int argc, char **argv)
{
    if (argc < 2) return 2;
    if (argc == 3) cancel_after = (unsigned)atoi(argv[2]);
    signal(SIGPIPE, SIG_IGN);
    bench_suite();
    run.duration = bench_now() - start;
    char path[1024];
    return save_report(&run, argv[1], 1, path, sizeof path) ? 0 : 3;
}
