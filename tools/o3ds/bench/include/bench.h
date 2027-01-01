#pragma once
#include <stdbool.h>

// Single UI thread only. Time is monotonic seconds, cancel is sticky within a run.
double bench_now(void);
bool bench_cancelled(void);
void bench_status(const char *message);
void bench_metric(const char *key, double value, const char *unit);
void bench_error(const char *key, const char *message);
void bench_poll_power(void);

// Opt-in probe on core 0, inactive during the ordinary network test.
void bench_probe_start(void);
void bench_probe_finish(const char *key);
