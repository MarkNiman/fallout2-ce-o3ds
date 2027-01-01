#include "report.h"

#include <errno.h>
#include <fcntl.h>
#include <math.h>
#include <stdio.h>
#include <string.h>
#include <unistd.h>

#define CAPACITY(a) (sizeof(a) / sizeof((a)[0]))

const char *report_status(const Report *r)
{
    if (r->cancelled) return "cancelled";
    return (r->truncated || r->issues || !r->count) ? "incomplete" : "ok";
}

void add_issue(Report *r, const char *key, const char *message)
{
    if (r->issues == CAPACITY(r->errors)) {
        r->truncated = true;
        return;
    }
    snprintf(r->errors[r->issues++], sizeof r->errors[0], "%s: %s", key, message);
}

bool add_metric(Report *r, const char *key, double value, const char *unit)
{
    if (!isfinite(value) || !*key || !*unit || strlen(key) >= sizeof r->metrics[0].key ||
        strlen(unit) >= sizeof r->metrics[0].unit || r->count == CAPACITY(r->metrics)) {
        add_issue(r, "report", "invalid metric or limit reached");
        return false;
    }
    for (unsigned i = 0; i < r->count; ++i) {
        if (strcmp(r->metrics[i].key, key) == 0) {
            add_issue(r, key, "duplicate metric");
            return false;
        }
    }
    Metric *m = &r->metrics[r->count++];
    strcpy(m->key, key);
    strcpy(m->unit, unit);
    m->value = value;
    return true;
}

static void string(FILE *f, const char *s)
{
    fputc('"', f);
    while (*s) {
        unsigned char c = (unsigned char)*s++;
        if (c == '"' || c == '\\') fputc('\\', f);
        if (c < 32 || c > 126) fprintf(f, "\\u%04x", (unsigned)c);
        else fputc(c, f);
    }
    fputc('"', f);
}

static void optional(FILE *f, int value, int divisor)
{
    if (value < 0) fputs("null", f);
    else fprintf(f, "%.8g", (double)value / divisor);
}

static void write_json(FILE *f, const Report *r)
{
    fputs("{\"schema\":1,\"build\":", f);
    string(f, r->build);
    fputs(",\"mode\":", f);
    string(f, r->mode);
    fputs(",\"model_id\":", f);
    optional(f, r->model, 1);
    fprintf(f, ",\"status\":\"%s\",\"seconds\":%.6f,\"metrics\":{\n",
            report_status(r), r->duration);
    for (unsigned i = 0; i < r->count; ++i) {
        const Metric *m = &r->metrics[i];
        if (i) fputs(",\n", f);
        string(f, m->key);
        fprintf(f, ":{\"value\":%.10g,\"unit\":", m->value);
        string(f, m->unit);
        fputc('}', f);
    }
    fputs("\n},\"errors\":[", f);
    for (unsigned i = 0; i < r->issues; ++i) {
        if (i) fputc(',', f);
        string(f, r->errors[i]);
    }
    fprintf(f, "],\"truncated\":%s,\"power\":[\n", r->truncated ? "true" : "false");
    for (unsigned i = 0; i < r->samples; ++i) {
        const PowerSample *p = &r->power[i];
        if (i) fputs(",\n", f);
        fprintf(f, "{\"t_s\":%.4f,\"percent\":", p->time_s);
        optional(f, p->percent256, 256);
        fputs(",\"mV\":", f);
        optional(f, p->millivolts, 1);
        fputs(",\"pcb_C\":", f);
        if (p->temperature == -999) fputs("null", f);
        else fprintf(f, "%d", p->temperature);
        fputs(",\"level_0_5\":", f);
        optional(f, p->level, 1);
        fputs(",\"charging\":", f);
        fputs(p->charging < 0 ? "null" : p->charging ? "true" : "false", f);
        fputc('}', f);
    }
    fputs("\n]", f);
    if (r->trial_count) {
        // Columnar layout keeps the maximum 240-trial document below the
        // FTP helper's 128 KiB limit without SD writes during measurement.
        const char *columns[] = {
            "packets", "size", "batch", "threaded", "requested_bytes", "pps", "skipped",
            "received", "elapsed_us", "poll_calls", "poll_us", "recv_calls", "recv_us",
            "duplicates", "reordered", "invalid", "loss_runs", "longest_loss",
            "max_batch", "max_gap_us", "sent_us", "buf_status", "actual_buf_bytes"
        };
        _Static_assert(CAPACITY(columns) == SUITE_STATS + 7, "suite columns");
        fputs(",\"trial_fields\":[", f);
        for (unsigned i = 0; i < CAPACITY(columns); ++i) {
            if (i) fputc(',', f);
            string(f, columns[i]);
        }
        fputs("],\"trials\":[\n", f);
        for (unsigned i = 0; i < r->trial_count; ++i) {
            const SuiteTrial *t = &r->trials[i];
            if (i) fputs(",\n", f);
            fprintf(f, "[%lu,%lu,%lu,%lu,%lu,%lu,%d", (unsigned long)t->packets,
                    (unsigned long)t->size, (unsigned long)t->batch, (unsigned long)t->threaded,
                    (unsigned long)t->requested_bytes, (unsigned long)t->pps, t->skipped);
            for (unsigned j = 0; j < SUITE_STATS; ++j) {
                if (t->skipped) fputs(",null", f);
                else fprintf(f, ",%lu", (unsigned long)t->stats[j]);
            }
            fputc(']', f);
        }
        fputc(']', f);
    }
    fputs("}\n", f);
}

bool save_report(const Report *r, const char *directory, unsigned long long id,
                 char *path, size_t capacity)
{
    if (!directory || !*directory || !isfinite(r->duration) || r->duration < 0)
        return false;
    // Only create new files, including across restarts or a reset console clock.
    for (unsigned i = 0; i < 100; ++i) {
        int n = snprintf(path, capacity, "%s/run-%llu-%02u.json", directory, id, i);
        if (n < 0 || (size_t)n >= capacity) return false;
        int fd = open(path, O_WRONLY | O_CREAT | O_EXCL, 0600);
        if (fd < 0) {
            if (errno == EEXIST) continue;
            return false;
        }
        FILE *f = fdopen(fd, "w");
        if (!f) {
            close(fd);
            unlink(path);
            return false;
        }
        write_json(f, r);
        bool ok = !ferror(f) && fflush(f) == 0 && fsync(fd) == 0;
        if (fclose(f) != 0) ok = false;
        if (!ok) unlink(path);
        return ok;
    }
    return false;
}
