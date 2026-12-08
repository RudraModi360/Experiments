FROM python:latest

# SECURITY BUG: hardcoded secret baked into image layer
ENV API_SECRET=sk_live_hardcoded_99887766
ENV PYTHONUNBUFFERED=1

# BUG: WORKDIR is /app/src but COPY puts files into /app
WORKDIR /app/src
COPY requirements.txt /app/requirements.txt
RUN pip install -r /app/requirements.txt
COPY . /app

# BUG: runs as root (no non-root USER) and missing HEALTHCHECK
EXPOSE 8000
CMD ["python", "app.py"]
