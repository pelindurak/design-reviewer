FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 EXPORT_DATA_DIR=/data PORT=8080
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY config.py exporter.py pdf_render.py server.py store.py ./
RUN useradd --create-home app && mkdir /data && chown app /data
USER app
VOLUME /data
EXPOSE 8080
CMD ["python", "server.py"]
