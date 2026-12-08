# 비 마이 에이전트 「MCP Server 배포(Git 소스 빌드)」용 — 플랫폼 안에서 호스팅.
# 8080 은 플랫폼이 쓰므로 9000. 영구 볼륨이 없어 판은 컨테이너 안(재시작 시 사라질 수 있음).
# 환경 변수: PUBLIC_BASE_URL=https://<slug>.<domain> (필수) · MCP_TOKEN 은 넣지 않음(플랫폼 안 호출).
FROM python:3.13-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY casablanca_render ./casablanca_render
COPY packs ./packs
COPY _fonts_src_OFL ./_fonts_src_OFL
COPY plans ./plans
COPY server.py .
ENV PORT=9000 RENDER_DIR=/app/out/editions BMA_MODE=1
EXPOSE 9000
RUN useradd -m app && mkdir -p /app/out/editions /app/out/cache && chown -R app /app/out
USER app
CMD ["python", "server.py"]
