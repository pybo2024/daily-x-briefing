#!/usr/bin/env bash
set -euo pipefail

# One-click deploy to Google Cloud Run
# Usage:
#   GITHUB_TOKEN="github_pat_xxx" ./deploy.sh
# Optional overrides:
#   PROJECT_ID=gen-lang-client-0733894106 REGION=us-central1 SERVICE_NAME=x-workflow-mcp MCP_SECRET_PATH=<32-hex> ./deploy.sh

PROJECT_ID="${PROJECT_ID:-gen-lang-client-0733894106}"
REGION="${REGION:-us-central1}"
SERVICE_NAME="${SERVICE_NAME:-x-workflow-mcp}"
GITHUB_REPO="${GITHUB_REPO:-pybo2024/daily-x-briefing}"

if [[ -z "${GITHUB_TOKEN:-}" ]]; then
  echo "ERROR: 请先设置 GITHUB_TOKEN（只需对 ${GITHUB_REPO} 授予 Actions: Read and write 权限的 Fine-grained PAT）。" >&2
  echo "示例: GITHUB_TOKEN='github_pat_xxx' ./deploy.sh" >&2
  exit 1
fi

if [[ -z "${MCP_SECRET_PATH:-}" ]]; then
  MCP_SECRET_PATH="$(python3 -c 'import secrets; print(secrets.token_hex(16))')"
  echo "[info] 自动生成随机 MCP_SECRET_PATH（请妥善保存，下次更新部署时复用同一值以免 Gemini URL 变化）"
fi

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

echo "[1/2] 启用 Cloud Run / Cloud Build / Monitoring API（如已启用会自动跳过）..."
gcloud services enable run.googleapis.com cloudbuild.googleapis.com artifactregistry.googleapis.com monitoring.googleapis.com \
  --project="${PROJECT_ID}" --quiet

echo "[2/2] 部署 ${SERVICE_NAME} 到 Cloud Run (${PROJECT_ID} / ${REGION})..."
gcloud run deploy "${SERVICE_NAME}" \
  --source "${SCRIPT_DIR}" \
  --project "${PROJECT_ID}" \
  --region "${REGION}" \
  --allow-unauthenticated \
  --min-instances 0 \
  --max-instances 2 \
  --memory 256Mi \
  --cpu 1 \
  --timeout 60 \
  --set-env-vars "MCP_SECRET_PATH=${MCP_SECRET_PATH},GITHUB_TOKEN=${GITHUB_TOKEN},GITHUB_REPO=${GITHUB_REPO},GCP_PROJECT=${PROJECT_ID}" \
  --quiet

SERVICE_URL="$(gcloud run services describe "${SERVICE_NAME}" \
  --project "${PROJECT_ID}" \
  --region "${REGION}" \
  --format='value(status.url)')"

echo ""
echo "============================================================"
echo "部署成功！"
echo "健康检查: ${SERVICE_URL}/health"
echo "Gemini Custom App MCP URL（请保密，切勿公开）:"
echo "  ${SERVICE_URL}/mcp-${MCP_SECRET_PATH}"
echo "============================================================"
echo "后续步骤："
echo "1. 打开 https://gemini.google.com -> 设置 -> 关联应用 -> 添加自定义应用"
echo "2. 填入上面的 MCP URL 并保存"
echo "3. 建议：fetch_x_post / check_tweet_copy / get_publish_runs 可设为「始终允许」，"
echo "   publish_x_post 保留「每次询问」，防止误发推文。"
