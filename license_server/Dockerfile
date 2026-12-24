FROM python:3.12-slim

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY db.py security.py panel.py app.py ./

ENV LICENSE_HOST=0.0.0.0
ENV LICENSE_PORT=8765
VOLUME ["/app/data"]

EXPOSE 8765
CMD ["python", "app.py"]