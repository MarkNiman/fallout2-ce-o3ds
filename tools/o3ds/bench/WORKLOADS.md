# CPU, RAM and SD measurements

Use the same console, compiler options and power settings for comparisons.
Run each test at least three times and compare medians. These are synthetic
application workloads. They cannot determine the Wi-Fi bottleneck by themselves.

| Key | Work | Unit |
| --- | --- | --- |
| `cpu.int32` | xorshift32, shifts 13, 17 and 5 | million iterations/s |
| `cpu.float32` | single-precision recurrence `x = (3.9f * x) * (1.0f - x)` | million iterations/s |
| `mem.copy4k` | 256 copies per batch between two 4 KiB regions | MiB/s |
| `mem.copy1m` | one copy per batch between two 1 MiB regions | MiB/s |
| `sd.write` | 4 MiB sequential writes in 64 KiB blocks plus a final flush | MiB/s |
| `sd.read` | immediate sequential readback of those blocks | MiB/s |

CPU tests run on the app thread, with 32,768 dependent iterations per batch.
Each CPU and memory test warms up once, then sums batch durations until at
least 0.5 s has elapsed. Input checks are outside these intervals. CPU numbers
are specific to these two kernels. Memory numbers count copied payload once,
regardless of reads, writes or cache hits. Buffers are in the regular heap.

The SD test requires just over 4 MiB free including directory and report
space. It exclusively creates the first available `btest00.tmp` to
`btest31.tmp` in the output directory. It times the actual read/write calls
and final fsync, excluding creation, seek, verification, close and deletion.
The system and card may cache data, especially on immediate readback.
Every block must match its expected index and contents before rates are
reported. On cancellation or failure the app still attempts to remove only
the file it created. Sudden power loss or card removal can leave a scratch
file behind. Let the app finish or cancel it before powering off.
