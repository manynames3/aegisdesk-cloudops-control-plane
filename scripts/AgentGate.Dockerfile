FROM openpolicyagent/opa:1.16.1-static@sha256:6aeacdb587324ab38c83a572db8dca73e6f76c43a8ca25caa9d2fec83530c3a3 AS opa
FROM python:3.12-slim AS runtime
WORKDIR /srv
COPY --from=opa /opa /usr/local/bin/opa
COPY services/api/requirements.txt api.txt
COPY services/mcp-tools/*requirements.txt ./
RUN pip install --no-cache-dir -r api.txt -r requirements.txt -r agentgate-requirements.txt && pip check
ENV PYTHONPATH=/srv PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 AWS_EC2_METADATA_DISABLED=true \
    AEGISDESK_OPA_EXECUTABLE=/usr/local/bin/opa AEGISDESK_OPA_POLICY_PATH=/srv/policies \
    AEGISDESK_POLICY_MODE=opa_subprocess AGENTGATE_CONTAINER=1 AGENTGATE_WEB_ROOT=/srv/web \
    AGENTGATE_CONFIG=/etc/agentgate/config.json
COPY policies policies
COPY services/api/app app
COPY services/mcp-tools/agentgate.py gateway.py
COPY evals/agentgate/review.json scripts/agentgate_fixtures.py ./
COPY apps/web/out/gateway.html web/
COPY apps/web/out/_next web/_next
RUN chmod -R a+rX web
USER 65532:65532
CMD ["python","gateway.py"]
