# AgentCore Runtime runs linux/arm64 containers that serve /ping and /invocations on port 8080.
FROM --platform=linux/arm64 public.ecr.aws/docker/library/python:3.12-slim
WORKDIR /app
COPY runtime/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY handler.py case_lookup.py explain.json ./
COPY runtime/app.py .
USER 1000
EXPOSE 8080
CMD ["python", "app.py"]
