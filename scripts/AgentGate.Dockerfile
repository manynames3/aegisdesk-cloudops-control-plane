FROM openpolicyagent/opa:1.23.3-static@sha256:897ef5d4b6620fdefbf24cc2bcb82d1fddc66d0f89235f4ca723710b722323a2 AS opa
FROM python:3.12-alpine@sha256:3ed2b2d6f92e4b4fce1ae0ea0e6759f05799626387ec288962e947565ab7d3dc AS runtime
WORKDIR /srv
RUN apk upgrade --no-cache
COPY --from=opa /opa /usr/local/bin/opa
COPY services/mcp-tools/agentgate.lock ./
RUN pip install --no-cache-dir --only-binary=:all: --require-hashes -r agentgate.lock && pip check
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
