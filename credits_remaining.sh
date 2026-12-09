(
  set -a
  source ./.env || exit 1
  set +a

  curl -fsS https://openrouter.ai/api/v1/key \
    -H "Authorization: Bearer ${OPENROUTER_API_KEY:?Missing from .env}" |
    jq '.data | {usage, limit, limit_remaining}'
)