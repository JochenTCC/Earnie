# Web UI: test on a Raspberry Pi with 1 GB

Status: prepared 2026-12-25, not run yet. Question: does Earnie with the [web UI](web-ui.md) and OpenEMS Edge run on 1 GB without Streamlit, and how much memory stays free? So far this is only calculated ([web-ui-poc.md](web-ui-poc.md)). It comes before the largest page (house configurator), so that a wrong assumption is noticed early.

## Preparation

Raspberry Pi OS Lite 64-bit with Docker and the Compose plugin. A Pi with more memory works too: `total_mem=1024` in `/boot/firmware/config.txt`, then restart (`free -m` must show about 1 GB).

```bash
git clone --depth 1 -b claude/epic-thompson-9aapz9 https://github.com/JochenTCC/Earnie.git earnie-web-test
cd earnie-web-test
mkdir -p earnie_env/config earnie_env/runtime
```

Copy the `config` and `runtime` folders of an existing box installation into `earnie_env/`. They are copies: the test never touches the original. **Stop the original installation during the test**, otherwise two instances control the same plant, and the ports are taken.

A new installation without a configuration still needs Streamlit once (page 8 of the plan).

## Run

```bash
docker compose --project-directory . \
  -f docker/compose/earnie-box.yml -f docker/compose/earnie-box.web-ui.yml up -d --build
sudo sh docker/box-memory-log.sh memory-web.csv
```

The first build loads all Python packages and writes several hundred MB to the card. The web UI is on the same port as Streamlit, `http://<pi>:8501`.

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
| 9 | Analysis: open it with the longest log you have, switch to 28 days, then open the house configurator | time of the first visit; highest `earnie_mb` of the whole test |
| 10 | Leave it running for 24 hours | lowest `available_mb`, `swap_used_mb`, `throttled` other than `0x0` |
| 11 | For comparison: the same with `EARNIE_UI=streamlit` in front of the command, `memory-streamlit.csv` | difference |

Passed: no process ended for lack of memory (`dmesg | grep -i oom` is empty), no missed quarter hour, and `available_mb` stays above 100 all the time.

## End

```bash
docker compose --project-directory . \
  -f docker/compose/earnie-box.yml -f docker/compose/earnie-box.web-ui.yml down
```

Send the CSV files and what stood out. They hold only times and memory sizes.
