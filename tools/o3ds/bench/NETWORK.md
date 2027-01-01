# Bidirectional LAN benchmark

For one-button runs with multiple trials see [Auto Wi-Fi suite](SUITE-PC.md). This page describes the single-run modes and the reference workloads.

On a trusted private network, connect the PC and 3DS to the same LAN.
Close FTPD and start **Network** in the benchmark. On the PC, use the
IPv4 address shown on the console in place of the example. From the
repository root in PowerShell, within 90 seconds, run

```powershell
py -3 tools/o3ds/bench/host/network.py 192.168.1.37
```

The peer uses Python 3.9+ with no external dependencies. In a downloaded
package, run `py -3 network.py 192.168.1.37` from the directory containing
the script. On Linux/macOS replace `py -3` with `python3`. Wait for both
directions of both protocols to finish. B cancels on the console. Restart
the Network test before retrying. For a connection failure check the current
IP, AP client isolation, VPN routes and private-network firewall rules.
The console uses port 34567 for TCP and UDP. The PC binds UDP to its local
TCP source port, so run both peers on the same LAN without NAT between them.
An address-in-use error may clear on a new connection.

Only one peer is accepted. The console closes the listener after accepting
it. UDP traffic is restricted to the same endpoint and carries a per-session
cookie. The cookie prevents mixing up test sessions, it does not authenticate
the PC. Do not forward ports or use public Wi-Fi. The test transmits only
control messages, counters and synthetic payloads. Leave the lid open,
avoid sleep and keep console position, PC connection, and probe settings
constant. For repeatability, compare medians of at least three complete runs.

## Interpretation

Directions are always relative to the console. **rx** means PC to 3DS,
**tx** means 3DS to PC. The script prints bytes per second. Divide by 1024
for KiB/s, or multiply by 8 and divide by 1,000,000 for Mbit/s.

| Keys (replace D with rx or tx) | Definition |
| --- | --- |
| `tcp_D` | 4 MiB delivered over one TCP stream per direction, divided by receiver elapsed seconds. |
| `tcp_D_poll` | Fraction of the 3DS bulk loop spent waiting for readiness after a socket would block, in percent. This does not measure CPU utilization. |
| `udp_D` | Received unique payload bytes per second, excluding the eight-byte benchmark header. |
| `udp_D_loss` | Percent of expected packet sequence numbers missing after the receive window. |
| `udp_D_offer` | Payload bytes handed to the sender's socket per second, including pacing delays. |

Each UDP direction sends 3072 datagrams of 1200 bytes, targeting 1000
packets per second (1,192,000 payload B/s). The OS or radio can impose
lower rates or send bursts. This single offered load does not measure the
maximum UDP rate. Datagrams are counted once by sequence number even when
reordered. The receiver accepts late packets for up to 350 ms after the
TCP finish marker. A total loss towards the console ends the session
without transmitting UDP back. TCP and UDP rates include delivery of the
start signal. UDP timing ends at the later of the finish signal and last
accepted packet, excluding idle drain time.

The network loop bypasses FTP and SD file transfers. It still measures
the hosts, networking code, socket queues, wireless conditions and router
together. Packet loss can occur at either endpoint as well as over the air.
The optional CPU probe can perturb timings, especially while pacing UDP.
Detailed console metrics include any receive grace period in the UDP
receive probe. Normal and probe-assisted runs should be compared separately.

For a local protocol check on Linux run
`python3 -B tools/o3ds/bench/tests/test_network.py`. The tests compile the
C transport with shortened payloads, a loopback-only ephemeral listener and
no 3DS service calls. Their speeds say nothing about console performance.

## Optional core 0 probe

For **Network + CPU estimate**, a thread at priority 0x3f counts iterations
on application core 0 during a 750 ms idle calibration and each transfer.
It waits on an event between phases. Each `*_busy_est` equals
`100 * max(0, 1 - phase_iterations_per_second / probe.idle_rate)`.
The transmit TCP probe ends when the 3DS finishes passing bytes to its
socket. TCP throughput uses the receiver time instead. Both UDP probes
include pacing or waiting, including any receive grace period.

This estimates lost scheduling time on one core. System work, frequency
changes, cache effects and the worker itself can affect it. It gives
neither total CPU utilization nor utilization attributable solely to Wi-Fi.
Always collect a plain network baseline first. If calibration fails the
probe run is marked incomplete and the plain test remains available.
