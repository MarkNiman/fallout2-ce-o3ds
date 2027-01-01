#pragma once

#include <stdbool.h>
#include <stddef.h>
#include "suite.h"

typedef struct {
    char key[48], unit[20];
    double value;
} Metric;

typedef struct {
    double time_s;
    int percent256, millivolts, temperature, level, charging;
} PowerSample;

typedef struct {
    const char *mode, *build;
    int model;
    double duration;
    bool cancelled, truncated;
    unsigned count, issues, samples;
    Metric metrics[80];
    char errors[12][128];
    PowerSample power[128];
    unsigned trial_count;
    SuiteTrial trials[SUITE_LIMIT];
} Report;

bool add_metric(Report *r, const char *key, double value, const char *unit);
void add_issue(Report *r, const char *key, const char *message);
const char *report_status(const Report *r);
bool save_report(const Report *r, const char *directory, unsigned long long id,
                 char *path, size_t capacity);
