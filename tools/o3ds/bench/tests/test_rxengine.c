// Exercise the actual nonblocking trial loop with local sockets. No LAN needed.
#include "bench.h"
#include "rxengine.h"

#include <arpa/inet.h>
#include <assert.h>
#include <fcntl.h>
#include <pthread.h>
#include <signal.h>
#include <stdio.h>
#include <string.h>
#include <sys/socket.h>
#include <time.h>
#include <unistd.h>

typedef struct {
    int tcp[2], udp[2];
    RxConfig cfg;
} Fixture;

static pthread_t ui;
static unsigned checks, cancel_after;

double bench_now(void)
{
    struct timespec now;
    assert(!clock_gettime(CLOCK_MONOTONIC, &now));
    return now.tv_sec + now.tv_nsec * 1e-9;
}

bool bench_cancelled(void)
{
    assert(pthread_equal(pthread_self(), ui));
    return cancel_after && ++checks >= cancel_after;
}

static Fixture begin(uint32_t batch, uint32_t threaded)
{
    Fixture f = { .cfg = { .cookie = 0xbbeeff02, .packets = 16,
                            .size = 256, .batch = batch, .threaded = threaded } };
    assert(!socketpair(AF_UNIX, SOCK_STREAM, 0, f.tcp));
    assert(!socketpair(AF_UNIX, SOCK_DGRAM, 0, f.udp));
    assert(!fcntl(f.tcp[0], F_SETFL, O_NONBLOCK));
    assert(!fcntl(f.udp[0], F_SETFL, O_NONBLOCK));
    return f;
}

static void end(Fixture *f)
{
    for (int i = 0; i < 2; ++i) {
        assert(!close(f->tcp[i]));
        assert(!close(f->udp[i]));
    }
}

static void send_packet(Fixture *f, uint32_t seq, uint32_t cookie, uint32_t size)
{
    unsigned char data[1401] = {0};
    uint32_t fields[] = {htonl(cookie), htonl(seq)};
    memcpy(data, fields, sizeof fields);
    assert(size <= sizeof data);
    assert(send(f->udp[1], data, size, 0) == (ssize_t)size);
}

static void check_ready(Fixture *f)
{
    uint32_t word;
    assert(recv(f->tcp[1], &word, 4, MSG_WAITALL) == 4);
    assert(ntohl(word) == 0x52454144u);
}

static void full(uint32_t batch, uint32_t threaded)
{
    Fixture f = begin(batch, threaded);
    f.cfg.size = 1400;
    uint32_t stamp = htonl(12345);
    // Preload a whole burst, including malformed, stale and oversized packets.
    send_packet(&f, 7, f.cfg.cookie, 1401);
    send_packet(&f, 7, f.cfg.cookie, 4);
    send_packet(&f, 7, f.cfg.cookie + 1, f.cfg.size);
    send_packet(&f, 16, f.cfg.cookie, f.cfg.size);
    send_packet(&f, 7, f.cfg.cookie, f.cfg.size);
    send_packet(&f, 7, f.cfg.cookie, f.cfg.size);
    for (uint32_t i = 0; i < 16; ++i) {
        if (i != 7) send_packet(&f, i, f.cfg.cookie, f.cfg.size);
    }
    assert(send(f.tcp[1], &stamp, sizeof stamp, 0) == 4);
    RxStats stats;
    assert(!rx_run(f.tcp[0], f.udp[0], &f.cfg, &stats));
    check_ready(&f);
    assert(stats.received == 16 && stats.invalid == 4 && stats.reordered == 7);
    assert(stats.duplicates == 1 && !stats.loss_runs && !stats.longest_loss);
    assert(stats.max_batch == (batch == 1 ? 1 : 21));
    assert(stats.poll_calls == (batch == 1 ? 21 : 1) && stats.recv_calls == 21);
    assert(stats.elapsed_us && stats.sent_us == 12345 && stats.max_gap_us <= stats.elapsed_us);
    end(&f);
}

static void wait_ms(long millis)
{
    struct timespec req = { .tv_nsec = millis * 1000000L };
    assert(!nanosleep(&req, NULL));
}

static void *send_fragmented(void *arg)
{
    Fixture *f = arg;
    check_ready(f);
    // Control messages may arrive in pieces, and before the last UDP packet.
    uint32_t stamp = htonl(20000), next = htonl(0xaabbccdd);
    assert(send(f->tcp[1], &stamp, 2, 0) == 2);
    send_packet(f, 2, f->cfg.cookie, f->cfg.size);
    wait_ms(10);
    assert(send(f->tcp[1], (unsigned char *)&stamp + 2, 2, 0) == 2);
    assert(send(f->tcp[1], &next, 4, 0) == 4);
    send_packet(f, 6, f->cfg.cookie, f->cfg.size);
    wait_ms(10);
    send_packet(f, 4, f->cfg.cookie, f->cfg.size);
    return NULL;
}

static void partial(void)
{
    Fixture f = begin(32, 1);
    pthread_t sender;
    assert(!pthread_create(&sender, NULL, send_fragmented, &f));
    RxStats stats;
    assert(!rx_run(f.tcp[0], f.udp[0], &f.cfg, &stats));
    assert(!pthread_join(sender, NULL));
    assert(stats.received == 3 && stats.reordered == 1 && stats.sent_us == 20000);
    // [0..1], [3], [5], [7..15]
    assert(stats.loss_runs == 4 && stats.longest_loss == 9);
    assert(stats.max_gap_us <= stats.elapsed_us && stats.elapsed_us >= 15000);
    assert(stats.poll_us > stats.elapsed_us && stats.poll_us > 300000);
    uint32_t next;
    assert(recv(f.tcp[0], &next, 4, 0) == 4 && ntohl(next) == 0xaabbccdd);
    end(&f);
}

static void no_packets(void)
{
    Fixture f = begin(1, 0);
    f.cfg.packets = 8192;
    uint32_t stamp = htonl(1);
    assert(send(f.tcp[1], &stamp, 4, 0) == 4);
    RxStats stats;
    assert(!rx_run(f.tcp[0], f.udp[0], &f.cfg, &stats));
    check_ready(&f);
    assert(!stats.received && !stats.recv_calls && !stats.max_batch && !stats.max_gap_us);
    assert(stats.longest_loss == f.cfg.packets && stats.loss_runs == 1);
    assert(stats.elapsed_us && stats.elapsed_us < stats.poll_us);
    end(&f);
}

static void cancellation(uint32_t threaded)
{
    Fixture f = begin(32, threaded);
    checks = 0;
    cancel_after = 3;
    RxStats stats = { .received = 1234 };
    assert(rx_run(f.tcp[0], f.udp[0], &f.cfg, &stats) == -1 && stats.received == 1234);
    cancel_after = 0;
    end(&f);
}

static void bad_input(void)
{
    Fixture f = begin(32, 0);
    RxStats stats;
    f.cfg.size = 1401;
    assert(rx_run(f.tcp[0], f.udp[0], &f.cfg, &stats) == -1);
    f.cfg.size = 256;
    f.cfg.packets = 8193;
    assert(rx_run(f.tcp[0], f.udp[0], &f.cfg, &stats) == -1);
    f.cfg.packets = 16;
    uint32_t invalid = 0;
    assert(send(f.tcp[1], &invalid, 4, 0) == 4);
    assert(rx_run(f.tcp[0], f.udp[0], &f.cfg, &stats) == -1);
    check_ready(&f);
    assert(!shutdown(f.tcp[1], SHUT_WR));
    assert(rx_run(f.tcp[0], f.udp[0], &f.cfg, &stats) == -1);
    check_ready(&f);
    end(&f);
}

int main(void)
{
    alarm(10);
    signal(SIGPIPE, SIG_IGN);
    ui = pthread_self();
    for (uint32_t threaded = 0; threaded <= 1; ++threaded) {
        full(1, threaded);
        full(32, threaded);
        cancellation(threaded);
    }
    partial();
    no_packets();
    bad_input();
    puts("UDP RX, worker teardown, framing, timing, cancellation and loss tests passed");
    return 0;
}
