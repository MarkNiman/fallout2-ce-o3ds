#include "rxengine.h"
#include "bench.h"

#include <sys/types.h>
#include <sys/socket.h>
#include <arpa/inet.h>
#include <errno.h>
#include <poll.h>
#include <stdatomic.h>
#include <string.h>
#ifdef BENCH_HOST
#include <pthread.h>
#include <time.h>
#else
#include <3ds.h>
#endif

enum {
    RX_READY = 0x52454144, RX_MAX_SIZE = 1400, RX_MAX_COUNT = 8192,
    RX_TIMEOUT_S = 20, RX_POLL_MS = 20
};

typedef struct {
    int tcp, udp, result;
    RxConfig cfg;
    RxStats stats;
    atomic_bool stop, done;
    double check_at, poll_s, recv_s, last_arrival;
    uint32_t highest;
    unsigned char seen[RX_MAX_COUNT / 8];
} Trial;

static uint32_t us(double seconds)
{
    return (uint32_t)(seconds * 1e6 + 0.5);
}

static bool stopped(Trial *t)
{
    if (t->cfg.threaded) return atomic_load(&t->stop);
    // Keep HID/APT on the main thread and outside individual timed calls.
    double now = bench_now();
    if (now < t->check_at) return false;
    t->check_at = now + RX_POLL_MS / 1000.0;
    return bench_cancelled();
}

static bool would_block(void)
{
    return errno == EAGAIN || errno == EWOULDBLOCK;
}

static bool send_ready(Trial *t, double end)
{
    uint32_t ready = htonl(RX_READY);
    size_t pos = 0;
    while (pos < sizeof ready && bench_now() < end && !stopped(t)) {
        ssize_t n = send(t->tcp, (unsigned char *)&ready + pos, sizeof ready - pos, 0);
        if (n > 0) pos += n;
        else if (n < 0 && errno == EINTR) continue;
        else if (n < 0 && would_block()) {
            struct pollfd p = { .fd = t->tcp, .events = POLLOUT };
            int rc = poll(&p, 1, RX_POLL_MS);
            if ((rc < 0 && errno != EINTR) || (rc > 0 && !(p.revents & POLLOUT)))
                return false;
        } else return false;
    }
    return pos == sizeof ready;
}

static bool seen(const Trial *t, uint32_t seq)
{
    return (t->seen[seq / 8] & (1u << (seq % 8))) != 0;
}

static void record_datagram(Trial *t, const unsigned char *buf, ssize_t n, double arrival)
{
    RxStats *s = &t->stats;
    uint32_t header[2];
    if (n != (ssize_t)t->cfg.size) {
        ++s->invalid;
        return;
    }
    memcpy(header, buf, sizeof header);
    uint32_t seq = ntohl(header[1]);
    if (ntohl(header[0]) != t->cfg.cookie || seq >= t->cfg.packets) {
        ++s->invalid;
        return;
    }
    if (seen(t, seq)) {
        ++s->duplicates;
        return;
    }
    t->seen[seq / 8] |= 1u << (seq % 8);
    if (seq < t->highest) ++s->reordered;
    else t->highest = seq;
    if (s->received) {
        uint32_t gap = us(arrival - t->last_arrival);
        if (gap > s->max_gap_us) s->max_gap_us = gap;
    }
    ++s->received;
    t->last_arrival = arrival;
}

static bool drain(Trial *t, double end)
{
    // One extra byte distinguishes oversized datagrams even without MSG_TRUNC.
    unsigned char buf[RX_MAX_SIZE + 1];
    RxStats *s = &t->stats;
    uint32_t dequeued = 0;
    // Bound each drain so a continuously busy socket cannot starve TCP or B.
    for (uint32_t i = 0; i < t->cfg.batch; ++i) {
        double before = bench_now();
        if (before >= end) break;
        ssize_t n = recv(t->udp, buf, t->cfg.size + 1, 0);
        double after = bench_now();
        t->recv_s += after - before;
        ++s->recv_calls;
        if (n < 0) {
            if (would_block()) break;
            if (errno == EINTR) continue;
            return false;
        }
        ++dequeued;
        record_datagram(t, buf, n, after);
        if (s->received == t->cfg.packets) break;
    }
    if (dequeued > s->max_batch) s->max_batch = dequeued;
    return true;
}

static void summarize(Trial *t, double elapsed)
{
    RxStats *s = &t->stats;
    s->elapsed_us = us(elapsed);
    s->poll_us = us(t->poll_s);
    s->recv_us = us(t->recv_s);
    // Missing runs in sequence order after the final grace period, including
    // leading and trailing holes. An out-of-order arrival can fill a hole.
    uint32_t run = 0;
    for (uint32_t seq = 0; seq < t->cfg.packets; ++seq) {
        if (seen(t, seq)) run = 0;
        else {
            if (++run == 1) ++s->loss_runs;
            if (run > s->longest_loss) s->longest_loss = run;
        }
    }
}

static int receive_trial(Trial *t)
{
    RxStats *s = &t->stats;
    struct pollfd p[] = {
        { .fd = t->udp, .events = POLLIN },
        { .fd = t->tcp, .events = POLLIN }
    };
    uint32_t word = 0;
    size_t pos = 0;
    double start = bench_now(), end = start + RX_TIMEOUT_S, finish = 0;
    if (!send_ready(t, end)) return -1;
    for (;;) {
        if (stopped(t)) return -1;
        double before = bench_now();
        if (before >= end) break;
        int timeout = (int)((end - before) * 1000) + 1;
        int rc = poll(p, s->sent_us ? 1 : 2, timeout < RX_POLL_MS ? timeout : RX_POLL_MS);
        double after = bench_now();
        t->poll_s += after - before;
        ++s->poll_calls;
        if (rc < 0 && errno == EINTR) continue;
        if (rc < 0) return -1;
        if (!rc) continue;
        if (p[0].revents & (POLLERR | POLLHUP | POLLNVAL)) return -1;
        // Never block waiting for the rest of a fragmented TCP marker while
        // UDP is ready. Poll only UDP once this word has been consumed.
        if (!s->sent_us && p[1].revents) {
            if (!(p[1].revents & POLLIN)) return -1;
            ssize_t n = recv(t->tcp, (unsigned char *)&word + pos, sizeof word - pos, 0);
            if (!n || (n < 0 && errno != EINTR && !would_block())) return -1;
            if (n > 0) pos += n;
            if (pos == sizeof word) {
                s->sent_us = ntohl(word);
                finish = bench_now();
                if (!s->sent_us || s->sent_us > RX_TIMEOUT_S * 1000000u || finish >= end)
                    return -1;
                if (finish + 0.350 < end) end = finish + 0.350;
            }
        }
        if ((p[0].revents & POLLIN) && !drain(t, end)) return -1;
        if (s->sent_us && s->received == t->cfg.packets) break;
    }
    if (!s->sent_us || stopped(t)) return -1;
    // Account for the sender's finish and any accepted late arrivals. An empty
    // grace period affects poll counters but must not inflate elapsed_us.
    double last = finish > t->last_arrival ? finish : t->last_arrival;
    summarize(t, last - start);
    return s->elapsed_us ? 0 : -1;
}

#ifdef BENCH_HOST
static void *worker(void *arg)
#else
static void worker(void *arg)
#endif
{
    Trial *t = arg;
    t->result = receive_trial(t);
    atomic_store(&t->done, true);
#ifdef BENCH_HOST
    return NULL;
#endif
}

static int run_threaded(Trial *t)
{
    atomic_init(&t->stop, false);
    atomic_init(&t->done, false);
#ifdef BENCH_HOST
    pthread_t thread;
    if (pthread_create(&thread, NULL, worker, t)) return 1;
#else
    // The application core is available on Old 3DS without changing APT limits.
    Thread thread = threadCreate(worker, t, 16 * 1024, 0x31, 0, false);
    if (!thread) return 1;
#endif
    while (!atomic_load(&t->done)) {
        if (bench_cancelled()) {
            atomic_store(&t->stop, true);
            break;
        }
#ifdef BENCH_HOST
        struct timespec pause = { .tv_nsec = RX_POLL_MS * 1000000 };
        nanosleep(&pause, NULL);
#else
        svcSleepThread(RX_POLL_MS * 1000000LL);
#endif
    }
#ifdef BENCH_HOST
    pthread_join(thread, NULL);
#else
    threadJoin(thread, UINT64_MAX);
    threadFree(thread);
#endif
    return atomic_load(&t->stop) ? -1 : t->result;
}

int rx_run(int tcp, int udp, const RxConfig *cfg, RxStats *out)
{
    if (!cfg || !out || tcp < 0 || udp < 0 || tcp == udp ||
        cfg->packets < 16 || cfg->packets > RX_MAX_COUNT ||
        cfg->size < 256 || cfg->size > RX_MAX_SIZE ||
        (cfg->batch != 1 && cfg->batch != 32) || cfg->threaded > 1 ||
        bench_cancelled()) return -1;
    Trial t = { .tcp = tcp, .udp = udp, .cfg = *cfg };
    int rc = cfg->threaded ? run_threaded(&t) : receive_trial(&t);
    if (!rc) *out = t.stats;
    return rc;
}
