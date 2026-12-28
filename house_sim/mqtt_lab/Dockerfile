FROM python:3.14-slim

RUN pip install --no-cache-dir paho-mqtt==2.2.0

WORKDIR /app
COPY __init__.py __main__.py house_sim/
COPY core/ house_sim/core/
COPY device_sim/ house_sim/device_sim/

ENV PYTHONUTF8=1 PYTHONUNBUFFERED=1 TZ=Europe/Vienna
USER nobody
CMD ["python", "-m", "house_sim", "--mode", "device", "--config", "/config/house.json"]
