#pragma once

#include <stdint.h>

typedef struct {
    uint32_t cookie, packets, size, batch, threaded;
} RxConfig;

typedef struct {
    uint32_t received, elapsed_us, poll_calls, poll_us, recv_calls, recv_us;
    uint32_t duplicates, reordered, invalid, loss_runs, longest_loss;
    uint32_t max_batch, max_gap_us, sent_us;
} RxStats;

// Run one inbound trial on connected, nonblocking sockets. The caller owns
// both sockets. Send READY, then read exactly one network-order finish word.
// 0 = complete (including 100% loss), 1 = worker creation failed before READY,
// -1 = invalid request, I/O failure, timeout or cancellation. Only use stats
// on success. Called from the main thread, joins any worker before returning.
int rx_run(int tcp, int udp, const RxConfig *cfg, RxStats *out);
