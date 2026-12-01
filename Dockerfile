FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends fontconfig git && rm -rf /var/lib/apt/lists/*
# ffmpeg 7 (static, cu libass): aceeași generație cu cea pe care s-au testat montajele
COPY --from=mwader/static-ffmpeg:7.1 /ffmpeg /ffprobe /usr/local/bin/
WORKDIR /srv
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .
RUN (git -c safe.directory='*' -C /srv log -1 --format='%h %s' > /srv/VERSION 2>/dev/null) || true
ENV AGENTIE_HOME=/srv AGENTIE_DATA=/data PYTHONUTF8=1
VOLUME /data
EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
