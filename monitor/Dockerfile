FROM python:3.12-slim
WORKDIR /app
COPY secheck_monitor/ secheck_monitor/
ENV MONITOR_PORT=8200 PYTHONUNBUFFERED=1
EXPOSE 8200
# Runs as root: the Docker socket it has to stop containers through belongs to root
CMD ["python", "-m", "secheck_monitor"]
