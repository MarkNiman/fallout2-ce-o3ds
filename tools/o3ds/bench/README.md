# Old 3DS Lab v0.2

Standalone Homebrew Launcher benchmark for the original Nintendo 3DS LL/XL
(SPR-001). It uses libctru and citro2d/3d. No Fallout 2 files, CIA installation
or firmware changes are needed. Run on real hardware to obtain measurements.

Для проверки скорости загрузки в 3hs см. [Прокси на ПК](RELAY.md).
Достаточно одного файла `relay.py`, запускать бенчмарк на консоли не нужно.

## Быстрый старт на Windows

1. Распакуй **o3ds-bench-v0.2** в новую папку и открой в ней PowerShell.
   Нужен Python 3.9+ без дополнительных пакетов. ПК и 3DS должны быть
   в одной доверенной сети. Подставь IP с экрана консоли.
2. Включи FTPD на 3DS. Для обновления уже установленного приложения выполни
   `py -3 lab.py update 192.168.1.37`. Старая версия останется в файле
   `previous-*.bak`. При первой установке используй `install` вместо `update`.
   Дождись проверки и закрой FTPD.
3. Открой **Homebrew Launcher → Old 3DS Lab v0.2 → Auto Wi-Fi suite**.
   Нажми **A** один раз. Когда увидишь `Wait`, в течение 90 секунд запусти
   на ПК `py -3 suite.py 192.168.1.37`. Для короткой проверки добавь `--quick`.
4. Оставь крышку открытой. Между замерами кнопки нажимать не нужно.
   Для отмены нажми **B** на консоли или **Ctrl+C** на ПК. Дождись сохранения.
   CSV сохраняются сразу на ПК. Файл `suite-*.csv` содержит шаги UDP,
   а `reference-*.csv` появляется, если включён контрольный прогон.
5. Если нужны ещё и JSON, выйди из приложения, включи FTPD и выполни
   `py -3 lab.py fetch 192.168.1.37`. Закрой FTPD. Команда `py -3 summary.py`
   сводит общие метрики из папки `results`.

[Подробности автоматической серии и расшифровка CSV](SUITE-PC.md).
Команда `py -3 udp_steps.py 192.168.1.37` теперь выполняет четыре прежние
скорости с двумя способами приёма за одно подключение к **Auto Wi-Fi suite**.
Для одиночного замера в режиме **Network TCP + UDP** или **Network + CPU estimate**
по-прежнему используй `py -3 network.py 192.168.1.37`.

## Operation and interpretation

Use **Up/Down** to select and **A** to start. Leave the lid open. **B** cancels.
Results are paged with **Left/Right**, **A/B** returns to the menu and
**START** there exits. Reserve at least 5 MiB on SD. Use only a trusted LAN
for [installation and retrieval](TRANSFER.md) and the [network peer](NETWORK.md).

| Mode | Work |
| --- | --- |
| Auto Wi-Fi suite | [Automated PC-driven reference and UDP series](SUITE-PC.md). |
| Local suite | Runs CPU, memory, verified SD and graphics in sequence. |
| ARM11 | Dependent integer and float loops. |
| Memory copy | 4 KiB and 1 MiB copy sizes, application region size and free linear heap. |
| SD | 4 MiB temporary file, flush, readback and data comparison. See [workloads](WORKLOADS.md). |
| PICA200 | [Same synthetic isometric scene](GRAPHICS.md) with one and two views. |
| Network TCP + UDP | Both directions with a PC peer. No FTP or SD I/O within the transfers. |
| Network + CPU estimate | Same transfers plus an intrusive low-priority worker. See [method](NETWORK.md). |
| Battery log | Up to ten minutes with the screens on. **A** ends early. Keep brightness and charging state fixed. |

The application writes new schema 1 JSON files under `/3ds/o3ds-bench/`.
Each has a build ID, model ID if available, mode, elapsed seconds, status,
metrics with units, errors and power samples. Interrupted runs and failures
are retained for diagnosis. [summary.py](SUMMARY.md) excludes them. For
comparable results keep one console, build, power settings, wireless
environment and slider position per series. Keep different setups in
separate folders. Collect at least three successful repetitions.

Power samples use PTM and, if available, a read-only MCU query. Missing
measurements are null. `pcb_C` is board temperature, not CPU junction
temperature. The battery log samples every 5 seconds plus endpoints. It
reports the signed change in percentage points and mV and the highest
sampled board temperature where available. This short idle log cannot measure
capacity in mAh or predict play time. The other modes sample at phase
boundaries outside their timed loops.

## Build

From the repository root on Linux, run

```sh
bash tools/o3ds/bench/test-host.sh
make -C tools/o3ds/bench
```

The first command uses a C11 compiler and Python 3.9+. It tests the C
workloads, JSON export, LAN protocol using loopback, mocked FTP transfers
and summary tool. The second needs the devkitPro 3ds-dev toolchain.
Alternatively use the container in [.github/workflows/o3ds-bench.yml](../../../.github/workflows/o3ds-bench.yml)
from the repository root

```sh
docker run --rm -v "$PWD:/src" -w /src/tools/o3ds/bench \
  devkitpro/devkitarm@sha256:116afba8df8453961de2936ffab20dd441edf4d682856c1ec8b0e53d7ed0bbf5 \
  make BUILD_ID="$(git rev-parse HEAD)"
```

The output is `tools/o3ds/bench/build/o3ds-bench.3dsx`. CI packages the
app with its Python tools in **o3ds-bench-v0.2** and symbols in **o3ds-bench-debug**.
For a checkout, scripts are under `tools/o3ds/bench/host/`. In the ZIP they
are at the top level. Use the matching build and scripts together.
