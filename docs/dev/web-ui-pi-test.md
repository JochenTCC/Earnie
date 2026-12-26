# Web UI: test on a Raspberry Pi with 1 GB

Status: prepared 2026-12-25, not run yet. Question: does Earnie with the [web UI](web-ui.md) and OpenEMS Edge run on 1 GB without Streamlit, and how much memory stays free? So far this is only calculated ([web-ui-poc.md](web-ui-poc.md)). All pages meant for the box are rebuilt; the result decides which of them stay on it ([review](web-ui.md#what-has-to-run-on-the-box)).

## Preparation

Raspberry Pi OS Lite 64-bit with Docker and the Compose plugin. A Pi with more memory works too, see "Limit the memory" below.

```bash
git clone --depth 1 -b claude/epic-thompson-9aapz9 https://github.com/JochenTCC/Earnie.git earnie-web-test
cd earnie-web-test
mkdir -p earnie_env/config earnie_env/runtime
```

Copy the `config` and `runtime` folders of an existing box installation into `earnie_env/`. They are copies: the test never touches the original. **Stop the original installation during the test**, otherwise two instances control the same plant, and the ports are taken.

Without an existing installation leave both folders empty: the web UI starts with the setup assistant (step 7). OpenEMS keeps its settings in Docker volumes of the project `earnie-box`; an earlier box installation on the same Pi shares them.

### A year of log

The analysis page takes the most memory with a long log. When the copied log is shorter, extend the **copy** to a year (about 300 MB on the card, needs at least a few planning runs with measured values in it):

```bash
sudo python3 studies/poc_web_ui/year_log.py earnie_env/runtime
```

It repeats the existing entries in monthly archives ending in `.loadtest` and leaves the log itself alone; `--remove` deletes them. The figures on the page then mean nothing, only the memory and the time do.

## Build

With all of the memory, before it is limited:

```bash
docker compose --project-directory . \
  -f docker/compose/earnie-box.yml -f docker/compose/earnie-box.web-ui.yml build
```

## Limit the memory

Only on a Pi with more than 1 GB:

```bash
echo 'total_mem=1024' | sudo tee -a /boot/firmware/config.txt
sudo reboot
```

Afterwards `free -m` must show about 1000 MB in the column `total`. If it does not, stop here: the test would say nothing. After the test remove the line again and restart.

## Run

```bash
cd earnie-web-test
export EARNIE_CYCLE_TIMING=1
docker compose --project-directory . \
  -f docker/compose/earnie-box.yml -f docker/compose/earnie-box.web-ui.yml up -d
sudo systemd-run --unit=earnie-memlog --working-directory="$PWD" /bin/sh docker/box-memory-log.sh memory-web.csv
tail -f memory-web.csv
```

`systemd-run` keeps the log running after the terminal is closed; it ends with a restart of the Pi. The first build loads all Python packages and writes several hundred MB to the card. The web UI is on the same port as Streamlit, `http://<pi>:8501`.

## Test plan

| # | Step | Look at |
| --- | --- | --- |
| 1 | Start, wait 15 minutes without a window | `docker ps` shows `healthy`; a plan every quarter hour |
| 2 | Open the Cockpit on a phone and a PC, leave both open for an hour | memory settles instead of growing |
| 3 | Visit every page once, download a support package | highest value of `earnie_mb` |
| 4 | „Optimierer-Dienst“ → restart | the page comes back by itself; the container keeps running (`docker ps`, uptime) |
| 5 | Smarthome backend: search and test the connection | memory of the extra process |
| 6 | EHAL-Com: values match the plant | only read; use the write test only if the plant may be controlled |
| 7 | Only with a new, empty configuration folder: start page, setup assistant up to „Übernehmen“ | place search and map work; the pages Cockpit and devices appear after the smart home is set up |
| 8 | House configurator: open it, change one value and set it back, while a planning run starts (minute 14, 29, 44 or 59) | time until the page answers; highest `earnie_mb` (an extra process); it falls again 15 minutes after the last input |
| 9 | Analysis: open it with a year of log (see above), switch to 28 days, then open the house configurator | time of the first visit; highest `earnie_mb` of the whole test |
| 10 | Leave it running for 24 hours | lowest `available_mb`, `swap_used_mb`, `throttled` other than `0x0` |
| 11 | For comparison: the same with `EARNIE_UI=streamlit` in front of the command, `memory-streamlit.csv` | difference |
| 12 | Optional: the [image without Streamlit](web-ui.md#image-without-streamlit), `-f docker/compose/earnie-box.web-slim.yml` as the third file for `build` and `up -d`, `memory-slim.csv`; steps 3, 8 and 9 again | difference to step 3, 8 and 9; about 25 MB less in the editor process |

Passed: no process ended for lack of memory (`dmesg | grep -i oom` is empty), no missed quarter hour, and `available_mb` stays above 100 all the time.

## End

```bash
free -m; getconf PAGESIZE; sudo dmesg | grep -i oom
sudo systemctl stop earnie-memlog
docker compose --project-directory . \
  -f docker/compose/earnie-box.yml -f docker/compose/earnie-box.web-ui.yml down
```

Without `-v`: that would delete the OpenEMS settings. Send the output of the first line, the CSV files, `earnie_env/runtime/timing/cycles.jsonl` and what stood out.
