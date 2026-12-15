import os

# Local-first: LiteLLM would otherwise download its model price map from GitHub on import.
# It's public data (no keys or chats are sent), but the app has no need to phone out for it.
os.environ.setdefault("LITELLM_LOCAL_MODEL_COST_MAP", "True")
