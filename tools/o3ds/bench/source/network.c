// One explicitly requested benchmark session on a trusted LAN. No file I/O.
#include "network.h"
#include "bench.h"
#include "suite_io.h"

#include <stddef.h>
#include <sys/types.h>
#include <arpa/inet.h>
#include <errno.h>
#include <fcntl.h>
#include <netinet/in.h>
#include <poll.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <unistd.h>
#ifndef BENCH_HOST
#include <3ds.h>
#include <malloc.h>
#else
#include <time.h>
#define bench_probe_start() ((void)0)
#define bench_probe_finish(key) ((void)0)
#endif

enum {
    PORT = 34567, MAGIC = 0x4F334231, // "O3B1"
    READY = 0x52454144, PACKET = 1200,
#ifdef BENCH_HOST
    TCP_BYTES = 256 * 1024, PACKETS = 160,
#else
    TCP_BYTES = 4 * 1024 * 1024, PACKETS = 3072,
#endif
};

static unsigned char block[16384];
static double next_check;
static bool cancelled;

static unsigned reference_id;

static void net_metric(const char *key, double value, const char *unit)
{
    if (!reference_id) {
        bench_metric(key, value, unit);
        return;
    }
    char field[48];
    snprintf(field, sizeof field, "ref%u.%s", reference_id, key);
    bench_metric(field, value, unit);
}

static bool active(double end)
{
    double now = bench_now();
    if (now >= next_check) {
        next_check = now + 0.04;
        cancelled = cancelled || bench_cancelled();
    }
    return !cancelled && now < end;
}

static bool ready(int fd, short events, double end)
{
    struct pollfd p = { .fd = fd, .events = events };
    while (active(end)) {
        int rc = poll(&p, 1, 40);
        if (rc > 0) return (p.revents & events) != 0;
        if (rc < 0 && errno != EINTR) return false;
    }
    return false;
}

static bool retryable(void)
{
    return errno == EAGAIN || errno == EWOULDBLOCK || errno == EINTR;
}

// The deadline applies to the whole phase, including short I/O and retries.
static bool stream(int fd, bool tx, void *data, size_t size, double end, double *wait)
{
    unsigned char *p = data;
    while (size && active(end)) {
        size_t n = size < sizeof(block) ? size : sizeof(block);
        ssize_t rc = tx ? send(fd, p, n, 0) : recv(fd, p, n, 0);
        if (rc > 0) {
            size -= rc;
            if (data != block) p += rc; // Reuse scratch buffer for bulk transfers.
        } else if (rc < 0 && retryable()) {
            double before = bench_now();
            if (!ready(fd, tx ? POLLOUT : POLLIN, end)) return false;
            if (wait) *wait += bench_now() - before;
        } else return false;
    }
    return size == 0;
}

bool net_read(int fd, void *data, size_t size, unsigned timeout_s)
{
    return stream(fd, false, data, size, bench_now() + timeout_s, NULL);
}

bool net_write(int fd, void *data, size_t size)
{
    return stream(fd, true, data, size, bench_now() + 5, NULL);
}

static bool put(int fd, uint32_t value)
{
    uint32_t word = htonl(value);
    return stream(fd, true, &word, sizeof(word), bench_now() + 5, NULL);
}

static bool get(int fd, uint32_t *value, double end)
{
    uint32_t word;
    if (!stream(fd, false, &word, sizeof(word), end, NULL)) return false;
    *value = ntohl(word);
    return true;
}

static uint32_t micros(double t)
{
    if (t <= 0 || t > 70) return 0; // e.g. system sleep
    return (uint32_t)(t * 1000000.0 + 0.5);
}

static bool tcp_test(int fd)
{
    uint32_t value;
    double wait = 0;
    bench_status("TCP: PC -> 3DS");
    if (!put(fd, TCP_BYTES)) return false;
    bench_probe_start();
    double start = bench_now();
    if (!put(fd, PACKETS) ||
        !stream(fd, false, block, TCP_BYTES, start + 60, &wait)) return false;
    double elapsed = bench_now() - start;
    bench_probe_finish("tcp_rx_busy_est");
    uint32_t us = micros(elapsed);
    if (!us) return false;
    net_metric("tcp_rx", TCP_BYTES * 1e6 / us, "B/s");
    net_metric("tcp_rx_poll", 100 * wait / elapsed, "%");

    // Do not echo data from the client back to the network.
    memset(block, 0, sizeof(block));
    bench_status("TCP: 3DS -> PC");
    if (!put(fd, us) || !get(fd, &value, bench_now() + 5) || value != READY) return false;
    bench_probe_start();
    start = bench_now();
    wait = 0;
    if (!stream(fd, true, block, TCP_BYTES, start + 60, &wait)) return false;
    elapsed = bench_now() - start;
    bench_probe_finish("tcp_tx_busy_est");
    if (!get(fd, &us, bench_now() + 10) || !us || us > 70000000) return false;
    net_metric("tcp_tx", TCP_BYTES * 1e6 / us, "B/s");
    if (elapsed > 0) net_metric("tcp_tx_poll", 100 * wait / elapsed, "%");
    return true;
}

// Each UDP packet has an 8-byte cookie/sequence header, excluded from goodput.
static bool udp_results(bool tx, uint32_t count, uint32_t recv_us, uint32_t sent_us)
{
    if (count > PACKETS || !recv_us || !sent_us ||
        recv_us > 30000000 || sent_us > 30000000) return false;
    const double scale = (PACKET - 8) * 1e6;
    net_metric(tx ? "udp_tx" : "udp_rx", count * scale / recv_us, "B/s");
    net_metric(tx ? "udp_tx_loss" : "udp_rx_loss", 100.0 * (PACKETS - count) / PACKETS, "%");
    net_metric(tx ? "udp_tx_offer" : "udp_rx_offer", PACKETS * scale / sent_us, "B/s");
    return true;
}

static bool udp_receive(int tcp, int udp, uint32_t cookie)
{
    static bool seen[PACKETS];
    memset(seen, 0, sizeof(seen));
    uint32_t count = 0, sent_us = 0;
    struct pollfd p[] = { { .fd = udp, .events = POLLIN }, { .fd = tcp, .events = POLLIN } };
    bench_probe_start();
    double start = bench_now(), end = start + 20, last = start;
    if (!put(tcp, READY)) return false;
    while (active(end)) {
        int rc = poll(p, sent_us ? 1 : 2, 40);
        if (rc < 0 && errno == EINTR) continue;
        if (rc < 0) return false;
        if (rc == 0) continue;
        if (p[0].revents & (POLLERR | POLLHUP | POLLNVAL)) return false;
        if (p[0].revents & POLLIN) {
            ssize_t n = recv(udp, block, PACKET + 1, 0);
            if (n < 0 && !retryable()) return false;
            if (n == PACKET) {
                uint32_t header[2];
                memcpy(header, block, sizeof(header));
                uint32_t seq = ntohl(header[1]);
                if (ntohl(header[0]) == cookie && seq < PACKETS && !seen[seq]) {
                    seen[seq] = true;
                    ++count;
                    last = bench_now();
                }
            }
        }
        if (!sent_us && p[1].revents) {
            if (!get(tcp, &sent_us, end) || !sent_us) return false;
            // Allow reordered datagrams after the TCP finish message.
            last = bench_now();
            end = last + 0.35;
        }
        if (sent_us && count == PACKETS) break;
    }
    uint32_t us = micros(last - start);
    if (cancelled || !sent_us) return false;
    bench_probe_finish("udp_rx_busy_est");
    if (!udp_results(false, count, us, sent_us)) return false;
    if (!put(tcp, count) || !put(tcp, us)) return false;
    return count != 0; // No return UDP traffic without a packet from the TCP peer.
}

static bool udp_transmit(int tcp, int udp, uint32_t cookie)
{
    uint32_t count, us, value;
    memset(block, 0, PACKET);
    if (!get(tcp, &value, bench_now() + 5) || value != READY) return false;
    bench_probe_start();
    double start = bench_now(), end = start + 20;
    for (uint32_t i = 0; i < PACKETS; ++i) {
        if (!active(end)) return false;
        double delay = start + i * 0.001 - bench_now();
        if (delay > 0) {
#ifndef BENCH_HOST
            svcSleepThread((int64_t)(delay * 1e9));
#else
            struct timespec ts = { .tv_nsec = (long)(delay * 1e9) };
            nanosleep(&ts, NULL);
#endif
        }
        uint32_t header[] = { htonl(cookie), htonl(i) };
        memcpy(block, header, sizeof(header));
        for (;;) {
            ssize_t n = send(udp, block, PACKET, 0);
            if (n == PACKET) break;
            if (n >= 0 || !retryable() || !ready(udp, POLLOUT, end)) return false;
        }
    }
    uint32_t sent_us = micros(bench_now() - start);
    if (!sent_us) return false;
    bench_probe_finish("udp_tx_busy_est");
    return put(tcp, sent_us) && get(tcp, &count, end + 5) && get(tcp, &us, end + 5)
        && udp_results(true, count, us, sent_us) && put(tcp, READY);
}

int net_open_udp(const struct sockaddr_in *local, const struct sockaddr_in *peer)
{
    int udp = socket(AF_INET, SOCK_DGRAM, 0);
    if (udp < 0) return -1;
    if (bind(udp, (const struct sockaddr *)local, sizeof(*local)) < 0 ||
        connect(udp, (const struct sockaddr *)peer, sizeof(*peer)) < 0 ||
        fcntl(udp, F_SETFL, O_NONBLOCK) < 0) {
        close(udp);
        return -1;
    }
    return udp;
}

bool net_reference(int fd, int udp, uint32_t cookie, unsigned index)
{
    reference_id = index;
    bool success = tcp_test(fd);
    if (success) {
        bench_status("Reference UDP: PC -> 3DS");
        success = udp_receive(fd, udp, cookie);
    }
    if (success) {
        bench_status("Reference UDP: 3DS -> PC");
        success = udp_transmit(fd, udp, cookie);
    }
    reference_id = 0;
    return success;
}

static void session(struct sockaddr_in local, bool automatic)
{
    int listener = socket(AF_INET, SOCK_STREAM, 0);
    int tcp = -1, udp = -1;
    const char *failure = "Cannot listen on TCP";
    int reuse = 1;
    if (listener < 0) goto done;
    setsockopt(listener, SOL_SOCKET, SO_REUSEADDR, &reuse, sizeof(reuse));
    if (fcntl(listener, F_SETFL, O_NONBLOCK) < 0 ||
        bind(listener, (struct sockaddr *)&local, sizeof(local)) < 0 ||
        listen(listener, 1) < 0) goto done;

#ifdef BENCH_HOST
    socklen_t size = sizeof(local);
    if (getsockname(listener, (struct sockaddr *)&local, &size) < 0) goto done;
#endif
    char status[100];
    const char *ip = inet_ntoa(local.sin_addr);
    snprintf(status, sizeof status, "Wait: %s:%u (90s)\n\nPC: py -3 %s %s", ip,
             (unsigned)ntohs(local.sin_port), automatic ? "suite.py" : "network.py", ip);
    bench_status(status);
    failure = "No PC within 90s";
    struct sockaddr_in peer = {0};
    socklen_t addrlen = sizeof(peer);
    if (!ready(listener, POLLIN, bench_now() + 90)) goto done;
    tcp = accept(listener, (struct sockaddr *)&peer, &addrlen);
    close(listener);
    listener = -1;
    failure = "Handshake failed";
    uint32_t magic, cookie;
    if (tcp < 0 || fcntl(tcp, F_SETFL, O_NONBLOCK) < 0) goto done;
    if (automatic) {
        failure = suite_session(tcp, &local, &peer);
        goto done;
    }
    if (!get(tcp, &magic, bench_now() + 5) || magic != MAGIC ||
        !get(tcp, &cookie, bench_now() + 5)) goto done;
    failure = "TCP failed or timed out";
    if (!tcp_test(tcp)) goto done;

    // The PC binds UDP to the same address and port as its TCP connection.
    failure = "Cannot open UDP";
    udp = net_open_udp(&local, &peer);
    if (udp < 0) goto done;
    bench_status("UDP: PC -> 3DS");
    failure = "UDP receive failed";
    if (!udp_receive(tcp, udp, cookie)) goto done;
    bench_status("UDP: 3DS -> PC");
    failure = "UDP send failed";
    if (!udp_transmit(tcp, udp, cookie)) goto done;
    failure = NULL;
done:
    if (udp >= 0) close(udp);
    if (tcp >= 0) close(tcp);
    if (listener >= 0) close(listener);
    if (failure && !cancelled) bench_error("network", failure);
}

static void start_network(bool automatic)
{
    cancelled = false;
    next_check = 0;
    struct sockaddr_in local = { .sin_family = AF_INET, .sin_port = htons(PORT) };
#ifdef BENCH_HOST
    local.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
    local.sin_port = 0; // Host tests use an ephemeral TCP port.
    session(local, automatic);
#else
    void *soc = memalign(0x1000, 1024 * 1024);
    if (!soc || R_FAILED(socInit(soc, 1024 * 1024))) {
        free(soc);
        bench_error("network", "SOC startup failed");
        return;
    }
    local.sin_addr.s_addr = gethostid();
    if (!local.sin_addr.s_addr || local.sin_addr.s_addr == UINT32_MAX)
        bench_error("network", "Check Wi-Fi connection");
    else
        session(local, automatic);
    socExit();
    free(soc);
#endif
}


void bench_network(void)
{
    start_network(false);
}

void bench_suite(void)
{
    start_network(true);
}
