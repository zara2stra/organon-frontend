FROM python:3.12-bookworm
ADD ./requirements.txt /
ADD ./root_ca.pem /
RUN pip install --no-cache-dir -r /requirements.txt
RUN cat /root_ca.pem >> $(python -c "import certifi; print(certifi.where())")
ENV PYTHONUNBUFFERED=TRUE
WORKDIR /app
CMD gunicorn --enable-stdio-inheritance --log-level debug -w 8 -b 0.0.0.0:5000 main:app | tee /mnt/temp-files/logs/`date --iso-8601=seconds`.log
