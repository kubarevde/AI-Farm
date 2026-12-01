FROM python:3.12-slim@sha256:191083cdf6c7bda8c76158983163ead5d5cf7b77cf3033e805bb0f5296f51b4b
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 ACADEMY_DATA=/data
WORKDIR /app
RUN mkdir /data /secrets && chown 10001:10001 /data /secrets && chmod 0700 /secrets
COPY --chown=10001:10001 academy/ academy/
USER 10001:10001
EXPOSE 8765
CMD ["python","-m","academy","--host","0.0.0.0"]
