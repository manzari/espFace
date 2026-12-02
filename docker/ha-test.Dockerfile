# Python + Home Assistant + pytest-homeassistant-custom-component for integrations/homeassistant (scripts/test.sh).
FROM python:3.14.10-slim-trixie
ENV PYTHONDONTWRITEBYTECODE=1 PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1 PIP_ROOT_USER_ACTION=ignore
COPY integrations/homeassistant/requirements-test.txt /tmp/requirements-test.txt
RUN pip install -r /tmp/requirements-test.txt
