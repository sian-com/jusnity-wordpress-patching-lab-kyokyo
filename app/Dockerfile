FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# 公開ディレクトリ（サイト群の静的ページと動的ページ）
COPY site/ /srv/site/
COPY main.py cms_core.py ./

# 設定の穴：アプリは root のまま動き、公開ディレクトリ全体に書き込める
EXPOSE 8000
CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000"]
