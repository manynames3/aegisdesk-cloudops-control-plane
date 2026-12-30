FROM python:3.12-slim
WORKDIR /client
COPY services/mcp-tools/requirements.txt .
RUN python -m pip install --no-cache-dir -r requirements.txt
COPY scripts/agentgate-client.py .
USER 65534:65534
ENTRYPOINT ["python","-IB","/client/agentgate-client.py"]
