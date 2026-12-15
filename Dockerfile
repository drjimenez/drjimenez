FROM python:3.12-slim
WORKDIR /srv/signals
COPY signals/requirements-server.txt .
RUN pip install --no-cache-dir -r requirements-server.txt
COPY signals/ .
ENV STATE_DIR=/data/state
EXPOSE 8000
CMD ["uvicorn", "app.server:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers"]
