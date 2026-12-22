FROM python:3.14-slim

WORKDIR /app

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY app ./app

# A fixed UID, so that the owner of the mounted data/ can be set to match.
RUN useradd --uid 10001 --user-group --no-create-home app \
    && install -d -o app -g app data
USER app

EXPOSE 8000

# Keep a single worker: each one holds the whole snapshot in memory.
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
