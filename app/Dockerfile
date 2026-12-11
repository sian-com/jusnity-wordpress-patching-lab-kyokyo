FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

RUN groupadd -r appuser && useradd -r -g appuser -s /sbin/nologin appuser

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY site/ /srv/site/
COPY main.py cms_core.py ./

# アプリは非 root ユーザーで動かし、書き込みはアップロード先 (/srv/site/uploads) だけに限定する
RUN chown -R root:root /app /srv/site \
    && find /app /srv/site -type d -exec chmod 0755 {} + \
    && find /app /srv/site -type f -exec chmod 0644 {} + \
    && chown -R appuser:appuser /srv/site/uploads \
    && chmod 0755 /srv/site/uploads

USER appuser
EXPOSE 8000
CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000"]
