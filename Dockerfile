FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg fonts-inter fontconfig && rm -rf /var/lib/apt/lists/*
WORKDIR /srv
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .
ENV AGENTIE_HOME=/srv AGENTIE_DATA=/data \
    FONT_BOLD=/usr/share/fonts/opentype/inter/Inter-Black.otf \
    FONT_SEMI=/usr/share/fonts/opentype/inter/Inter-Bold.otf
VOLUME /data
EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
