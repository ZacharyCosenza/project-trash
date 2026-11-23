FROM python:3.12-slim
WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends libgomp1 curl \
    && rm -rf /var/lib/apt/lists/*

COPY pyproject.toml .
RUN python -c "import tomllib; print('\n'.join(tomllib.load(open('pyproject.toml', 'rb'))['project']['dependencies']))" > /tmp/requirements.txt \
    && sed -i 's/^xgboost$/xgboost-cpu/' /tmp/requirements.txt \
    && pip install --no-cache-dir -r /tmp/requirements.txt

COPY src/ src/
COPY conf/base/ conf/base/
COPY conf/fly/ conf/fly/
COPY scripts/ scripts/
RUN pip install --no-cache-dir --no-deps -e .

ENV CONF_ENV=fly
EXPOSE 8080
CMD ["python", "-m", "chat.web"]
