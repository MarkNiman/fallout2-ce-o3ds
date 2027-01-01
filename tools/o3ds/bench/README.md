# Old 3DS Lab

Standalone Homebrew Launcher benchmark for the original Nintendo 3DS LL/XL
(SPR-001). It uses libctru and citro2d/3d. No Fallout 2 files, CIA installation
or firmware changes are needed. Run on real hardware to obtain measurements.

## Быстрый старт на Windows

1. Распакуй архив **o3ds-bench** из GitHub Actions. Открой PowerShell в
   папке с `lab.py`. Нужен Python 3.9 или новее без дополнительных пакетов.
   В командах замени пример адреса на текущий IP консоли.
2. Запусти FTPD на консоли в домашней сети. При порте 5000 выполни
   `py -3 lab.py install 192.168.1.37`. Дождись проверки файла и закрой FTPD.
   Если программа уже есть, скрипт остановится. Для установки с карты
   скопируй `o3ds-bench.3dsx` в `/3ds/o3ds-bench/`.
3. Открой **Homebrew Launcher → Old 3DS Lab**. Выбери крестовиной
   **Network TCP + UDP** и нажми **A**. Пока консоль ждёт, в течение
   90 секунд запусти на ПК `py -3 network.py 192.168.1.37`.
   После завершения вернись в меню кнопкой **A**. Повтори три раза.
4. Для сравнения запусти **Network + CPU estimate** с той же командой.
   **Local suite** проверяет процессор, память, SD и стереорендеринг
   без подключения к ПК. Для стерео приподними ползунок 3D до комфортного уровня.
5. После сохранения выйди кнопкой **START**, снова открой FTPD и выполни
   `py -3 lab.py fetch 192.168.1.37`. Закрой FTPD. Команда
   `py -3 summary.py` выведет медианы. Исходные отчёты лежат в `results`.

Чтобы сопоставить тест с замерами FTPD через `/devZero`, сравнивай
`tcp_rx` со скоростью загрузки на консоль, а `tcp_tx` со скачиванием с неё.
Для КиБ/с раздели байты в секунду на 1024. Оба теста исключают скорость SD.
Расхождение само по себе не выявляет единственную причину ограничения.

## Operation and interpretation

Use **Up/Down** to select and **A** to start. Leave the lid open. **B** cancels.
Results are paged with **Left/Right**, **A/B** returns to the menu and
**START** there exits. Reserve at least 5 MiB on SD. Use only a trusted LAN
for [installation and retrieval](TRANSFER.md) and the [network peer](NETWORK.md).

| Mode | Work |
| --- | --- |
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
app with its Python tools in **o3ds-bench** and symbols in **o3ds-bench-debug**.
For a checkout, scripts are under `tools/o3ds/bench/host/`. In the ZIP they
are at the top level. Use the matching build and scripts together.
