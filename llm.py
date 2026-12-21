"""The only file that talks to the LLM. Works with any OpenAI-style API (Groq for dev, Cerebras for live)."""
import json
import os

import httpx
from dotenv import load_dotenv

load_dotenv()
BASE = os.environ["LLM_BASE_URL"]      # e.g. https://api.groq.com/openai/v1
KEY = os.environ["LLM_API_KEY"]
MODEL = os.environ["LLM_MODEL"]        # e.g. openai/gpt-oss-120b (Groq) or gpt-oss-120b (Cerebras)
EFFORT = os.environ.get("LLM_REASONING_EFFORT", "low")   # low / medium / high: more = smarter but pricier

# BLOCK: running token count, so we can work out cost per rescued shipment later
usage = {"input_tokens": 0, "output_tokens": 0}


# BLOCK: send system prompt + (masked) customer message, get JSON back
def classify(system_prompt, message):
    for attempt in range(2):
        try:
            r = httpx.post(
                BASE + "/chat/completions",
                headers={"Authorization": "Bearer " + KEY},
                json={
                    "model": MODEL,
                    "messages": [
                        {"role": "system", "content": system_prompt},
                        {"role": "user", "content": message},
                    ],
                    "response_format": {"type": "json_object"},   # forces valid JSON
                    "temperature": 0,                             # same input -> same answer
                    "reasoning_effort": EFFORT,                   # less "thinking" = fewer output tokens = cheaper
                },
                timeout=30,
            )
            r.raise_for_status()
            data = r.json()
            usage["input_tokens"] += data["usage"]["prompt_tokens"]
            usage["output_tokens"] += data["usage"]["completion_tokens"]
            return json.loads(data["choices"][0]["message"]["content"])
        except (httpx.HTTPError, json.JSONDecodeError, KeyError) as e:
            print("LLM failed:", e)
    # BLOCK: LLM down -> treat as unclear, so the customer gets asked again instead of a crash
    return {"intent": "unclear"}
