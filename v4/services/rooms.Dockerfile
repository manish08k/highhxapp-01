FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 NOTES_DIR=/data HOME=/tmp
RUN groupadd -g 10001 highhx && useradd -u 10001 -g highhx -M highhx && install -d -m 700 -o highhx -g highhx /data
WORKDIR /opt/highhx
COPY pyproject.toml ./
COPY highhxapp/ ./highhxapp/
RUN python -m pip install --no-cache-dir ".[identity,collaboration,conferencing,markdown]" && python -m pip check
USER 10001:10001
EXPOSE 8443
ENTRYPOINT ["highhx-rooms"]
CMD ["serve"]
