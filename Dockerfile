FROM python:3.12-alpine

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app ./app
COPY server.py .

EXPOSE 8080

ENTRYPOINT ["python", "server.py"]
