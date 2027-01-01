#include <assert.h>
#include <math.h>
#include <stdio.h>
#include <string.h>
#include "report.h"

int main(int argc, char **argv)
{
    assert(argc == 2);
    Report r = {.mode = "local", .build = "host", .model = -1, .duration = 1.125};
    char name[512];
    assert(strcmp(report_status(&r), "incomplete") == 0);
    assert(add_metric(&r, "cpu.int32", 123.5, "Miter/s"));
    r.power[r.samples++] = (PowerSample){0, -1, -1, -999, -1, -1};
    r.power[r.samples++] = (PowerSample){1, 82 * 256 + 128, 3900, 33, 4, 0};
    assert(!save_report(&r, argv[1], 50, name, 4));
    assert(save_report(&r, argv[1], 50, name, sizeof name));
    assert(!add_metric(&r, "cpu.int32", 0, "foo"));
    assert(!add_metric(&r, "bad", NAN, "foo"));
    add_issue(&r, "escape", "line\n\"quoted\"\\");
    assert(save_report(&r, argv[1], 50, name, sizeof name));
    r.cancelled = true;
    for (int i = 0; i < 20; ++i) add_issue(&r, "x", "y");
    assert(save_report(&r, argv[1], 50, name, sizeof name));
    r.duration = INFINITY;
    assert(!save_report(&r, argv[1], 50, name, sizeof name));
    return 0;
}
