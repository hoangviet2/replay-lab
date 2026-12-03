FROM python:3.12-slim-bookworm

# The nautilus_trader pin must match the dev group in pyproject.toml; numpy and pandas match uv.lock.
RUN pip install --no-cache-dir nautilus_trader==1.231.0 numpy==2.5.5 pandas==3.1.2

RUN useradd --uid 10001 --no-create-home --shell /usr/sbin/nologin runner
WORKDIR /app
COPY venue.py /app/venue.py
USER 10001
