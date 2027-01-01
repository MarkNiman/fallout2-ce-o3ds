// O3B2 runs all trials on one TCP connection. A fresh connected UDP socket
// isolates queues and restores the default buffer between trials.
#include "suite_io.h"
#include "rxengine.h"
#include "bench.h"

#include <arpa/inet.h>
#include <stdio.h>
#include <string.h>
#include <unistd.h>

#ifndef BENCH_BUILD
#define BENCH_BUILD "local"
#endif

static bool send_word(int tcp, uint32_t word)
{
    word = htonl(word);
    return net_write(tcp, &word, sizeof word);
}

static void set_buffer(int fd, uint32_t requested, uint32_t *status, uint32_t *actual)
{
    *status = requested ? 2u : 0u; // 0 default, 1 accepted, 2 rejected/unsupported
    *actual = 0;
#ifdef SO_RCVBUF
    int bytes = (int)requested;
    if (requested && setsockopt(fd, SOL_SOCKET, SO_RCVBUF, &bytes, sizeof bytes) == 0)
        *status = 1;
    socklen_t size = sizeof bytes;
    bytes = 0;
    if (getsockopt(fd, SOL_SOCKET, SO_RCVBUF, &bytes, &size) == 0 &&
        size == sizeof bytes && bytes > 0)
        *actual = (uint32_t)bytes; // May be larger, smaller or unchanged.
#else
    (void)fd;
#endif
}

static bool valid(const SuiteTrial *t)
{
    return t->packets >= 16 && t->packets <= 8192 &&
           t->size >= 256 && t->size <= 1400 &&
           (t->batch == 1 || t->batch == 32) && t->threaded <= 1 &&
           (t->requested_bytes == 0 || t->requested_bytes == 32768 ||
            t->requested_bytes == 131072) &&
           t->pps >= 100 && t->pps <= 1200 && t->packets <= t->pps * 12;
}

static bool reply(int tcp, const SuiteTrial *t)
{
    if (t->skipped) return send_word(tcp, SUITE_SKIP);
    uint32_t data[SUITE_STATS];
    for (unsigned i = 0; i < SUITE_STATS; ++i) data[i] = htonl(t->stats[i]);
    return net_write(tcp, data, sizeof data);
}

static bool receive_one(int udp, int tcp, uint32_t cookie, SuiteTrial *t)
{
    uint32_t status, actual;
    set_buffer(udp, t->requested_bytes, &status, &actual);
    RxConfig cfg = { cookie, t->packets, t->size, t->batch, t->threaded };
    RxStats s = {0};
    int rc = rx_run(tcp, udp, &cfg, &s);
    if (rc < 0) return false;
    t->skipped = rc != 0;
    const uint32_t data[] = {
        s.received, s.elapsed_us, s.poll_calls, s.poll_us, s.recv_calls, s.recv_us,
        s.duplicates, s.reordered, s.invalid, s.loss_runs, s.longest_loss,
        s.max_batch, s.max_gap_us, s.sent_us, status, actual
    };
    _Static_assert(sizeof data == sizeof t->stats, "suite result size");
    memcpy(t->stats, data, sizeof data);
    return true;
}

const char *suite_session(int tcp, const struct sockaddr_in *local, const struct sockaddr_in *peer)
{
    uint32_t magic;
    if (!net_read(tcp, &magic, sizeof magic, 5) || ntohl(magic) != SUITE_MAGIC)
        return "Use suite.py for Auto Wi-Fi";
    // A full git SHA needs a terminator in C. The protocol carries exactly 40 bytes.
    const char build[41] = BENCH_BUILD;
    if (!send_word(tcp, SUITE_MAGIC) || !net_write(tcp, build, sizeof build - 1))
        return "Cannot send build info";

    unsigned refs = 0, count = 0, skipped = 0, rejected = 0;
    char previous[48] = "";
    uint32_t used[SUITE_LIMIT + SUITE_REFERENCES];
    for (;;) {
        uint32_t cmd[7];
        if (!net_read(tcp, cmd, sizeof cmd, 30)) return "PC disconnected or idle";
        for (unsigned i = 0; i < 7; ++i) cmd[i] = ntohl(cmd[i]);
        uint32_t cookie = cmd[0];
        if (!cookie) {
            for (unsigned i = 1; i < 7; ++i)
                if (cmd[i]) return "Bad end marker";
            if (!count || count == skipped) return "No completed trials";
            bench_metric("suite.completed", count - skipped, "trials");
            bench_metric("suite.skipped", skipped, "trials");
            bench_metric("suite.buf_rejected", rejected, "trials");
            bench_metric("suite.references", refs, "runs");
            return send_word(tcp, SUITE_DONE) ? NULL : "Final ACK failed";
        }
        for (unsigned i = 0; i < count + refs; ++i)
            if (used[i] == cookie) return "Duplicate trial ID";
        SuiteTrial t = { .packets = cmd[1], .size = cmd[2], .batch = cmd[3],
                         .threaded = cmd[4], .requested_bytes = cmd[5], .pps = cmd[6] };
        bool ref = !t.packets;
        if (ref && (count || refs == SUITE_REFERENCES || t.size != 1200 ||
                    t.batch != 1 || t.threaded || t.requested_bytes || t.pps != 1000))
            return "Invalid reference";
        if (!ref && (count == SUITE_LIMIT || !valid(&t))) return "Invalid trial";
        used[count + refs] = cookie;

        int udp = net_open_udp(local, peer);
        if (udp < 0) return "Cannot open trial UDP";
        if (ref) {
            bool ok = net_reference(tcp, udp, cookie, ++refs);
            close(udp);
            if (!ok) return "Reference run failed";
            continue;
        }

        char status[176];
        snprintf(status, sizeof status,
                 "Trial %u  |  %s%s\n%lu B  %lu pps  %lu packets\n"
                 "Buffer request: %lu KiB\n\n%s\n\nAutomatic - no input needed",
                 count + 1, t.batch == 1 ? "one/poll" : "drain 32",
                 t.threaded ? " + thread" : "", (unsigned long)t.size,
                 (unsigned long)t.pps, (unsigned long)t.packets,
                 (unsigned long)t.requested_bytes / 1024, previous);
        bench_status(status);
        bool ok = receive_one(udp, tcp, cookie, &t);
        close(udp);
        if (!ok) return "UDP aborted, timed out or lost PC";
        // Send the completed row before processing a cancellation between trials.
        // Keep it on SD even if the peer is disconnected.
        bool delivered = reply(tcp, &t);
        bench_trial(&t);
        ++count;
        if (t.skipped) {
            ++skipped;
            strcpy(previous, "Previous: no worker available");
        } else {
            rejected += t.stats[14] == 2;
            snprintf(previous, sizeof previous, "Previous: %lu/%lu  %.2f%% loss",
                     (unsigned long)t.stats[0], (unsigned long)t.packets,
                     100.0 * (t.packets - t.stats[0]) / t.packets);
        }
        if (!delivered) return "Cannot send trial result";
        if (bench_cancelled()) return NULL;
    }
}
